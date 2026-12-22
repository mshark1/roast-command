"""Simulate the cooks described in scripts/*.json.

    py -3.14 simulate.py                 every story, every version
    py -3.14 simulate.py --story 169     one story (any part of its id)
    py -3.14 simulate.py --noise 0       turn sensor noise off (or --noise 1.5, --seed 7)

Units inside the solver are SI and Celsius. Scripts and output use F, inches and pounds.
"""
import argparse
import copy
import csv
import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
INCH = 0.0254
POUND = 0.45359237
SIGMA = 5.670e-8
LATENT = 2.35e6  # J per kg of water evaporated from a warm surface
ROOM_VAPOUR_PA = 1200.0  # ordinary kitchen air, about 50% humidity


def f_to_c(f):
    return (f - 32.0) / 1.8


def c_to_f(c):
    return c * 1.8 + 32.0


def to_minutes(clock):
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


def to_clock(minutes):
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def saturation_pa(t_c):
    """Vapour pressure over water (Magnus), capped at one atmosphere: at 100 C the water boils."""
    return np.minimum(610.94 * np.exp(17.625 * t_c / (t_c + 243.04)), 101325.0)


def evaporation_w_m2(t_surface_c, h_conv, wetness, vapour_pa=ROOM_VAPOUR_PA):
    """Heat carried off by evaporation, from the heat and mass transfer analogy.

    wetness is 1 for a free water surface and 0 for a dry one.
    """
    density_gap = (saturation_pa(t_surface_c) - vapour_pa) * 0.018015 / (8.314 * (t_surface_c + 273.15))
    mass_coefficient = h_conv / (1.0 * 1007.0 * 0.9)  # air rho * cp * Lewis^(2/3)
    return wetness * mass_coefficient * LATENT * np.maximum(density_gap, 0.0)


class Food:
    """A solid or hollow cylinder, solved in radius and length by explicit finite volumes.

    The two ends are the same, so only half the length is solved.
    """

    def __init__(self, r_out, length, t0_c, k, rho, cp, r_in=0.0, emissivity=0.9, wetness=0.0,
                 cavity_factor=0.0, cell=0.003):
        self.k, self.emissivity, self.wetness, self.cavity_factor = k, emissivity, wetness, cavity_factor
        self.r_in, self.r_out = r_in, r_out
        nr = max(4, round((r_out - r_in) / cell))
        nz = max(4, round(length / 2 / cell))
        self.dr, self.dz = (r_out - r_in) / nr, length / 2 / nz
        faces = r_in + self.dr * np.arange(nr + 1)
        self.r = (faces[1:] + faces[:-1]) / 2
        ring = math.pi * (faces[1:] ** 2 - faces[:-1] ** 2)
        self.t = np.full((nr, nz), float(t0_c))
        self.heat_capacity = rho * cp * ring[:, None] * self.dz * np.ones((1, nz))
        self.g_r = (k * 2 * math.pi * faces[1:-1] * self.dz / self.dr)[:, None]
        self.g_z = (k * ring / self.dz)[:, None]
        # Surfaces: name -> (index of the cells behind it, area, half-cell distance, exposure factor)
        self.surfaces = {
            "outer": ((-1, slice(None)), 2 * math.pi * r_out * self.dz, self.dr / 2, 1.0),
            "end": ((slice(None), -1), ring, self.dz / 2, 1.0)}
        if r_in > 0:
            self.surfaces["cavity"] = ((0, slice(None)), 2 * math.pi * r_in * self.dz, self.dr / 2, cavity_factor)
        self.t_surface = {n: self.t[s[0]].copy() for n, s in self.surfaces.items()}
        self.max_step = 0.4 / (k / (rho * cp) * (1 / self.dr ** 2 + 1 / self.dz ** 2))

    def step(self, dt, air_c, walls_c, h_conv, cover=1.0, evaporate=1.0,
             vapour_pa=ROOM_VAPOUR_PA):
        """Advance dt seconds. Returns heat taken from (air, walls) and lost to evaporation, in W."""
        t = self.t
        net = np.zeros_like(t)
        flow = self.g_r * (t[1:] - t[:-1])
        net[:-1] += flow
        net[1:] -= flow
        flow = self.g_z * (t[:, 1:] - t[:, :-1])
        net[:, :-1] += flow
        net[:, 1:] -= flow
        from_air = from_walls = steam = 0.0
        for name, (index, area, half, exposure) in self.surfaces.items():
            ts = self.t_surface[name]
            hc = h_conv * cover * exposure
            a, b = ts + 273.15, walls_c + 273.15
            hr = self.emissivity * SIGMA * (a * a + b * b) * (a + b) * cover * exposure
            q_evap = evaporation_w_m2(ts, hc, self.wetness * evaporate, vapour_pa)
            inside = self.k / half
            ts = (hc * air_c + hr * walls_c - q_evap + inside * t[index]) / (hc + hr + inside)
            net[index] += inside * (ts - t[index]) * area
            from_air += 2 * float(np.sum(hc * (air_c - ts) * area))
            from_walls += 2 * float(np.sum(hr * (walls_c - ts) * area))
            steam += 2 * float(np.sum(q_evap * area))
            self.t_surface[name] = ts
        self.t = t + dt * net / self.heat_capacity
        return from_air, from_walls, steam

    def pull_towards(self, reference_c, fraction):
        """Hidden heat loss or gain: move every cell this fraction of the way to the reference.

        The furthest cells change most and none can pass the reference. Returns joules added (negative is a loss).
        """
        change = fraction * (reference_c - self.t)
        self.t = self.t + change
        return 2 * float(np.sum(self.heat_capacity * change))

    def stored_joules(self):
        return 2 * float(np.sum(self.heat_capacity * self.t))

    def coldest_c(self):
        return float(self.t.min())

    def surface_c(self):
        """Outer surface, halfway along."""
        return float(self.t_surface["outer"][0])

    def at_depth_c(self, depth):
        """Temperature this far in from the outer surface, halfway along. Below zero is outside the meat."""
        radii = np.append(self.r, self.r_out)
        return float(np.interp(self.r_out - depth, radii, np.append(self.t[:, 0], self.t_surface["outer"][0])))


class Oven:
    """Two lumps: heavy walls, which the elements heat, and light air, which the thermostat senses.

    Steam from the food builds up inside and leaves by the vent, whose draught weakens as the oven cools.
    """

    def __init__(self, spec, room_c):
        self.offset, self.band = spec["offset_f"] / 1.8, spec["cycle_f"] / 1.8
        self.c_walls, self.c_air = spec["wall_heat_j_per_k"], spec["air_heat_j_per_k"]
        self.g_link, self.g_loss = spec["air_wall_w_per_k"], spec["loss_w_per_k"]
        self.g_door, self.power = spec["door_open_w_per_k"], spec["heater_w"]
        self.room, self.set_c, self.on = room_c, f_to_c(spec["set_f"]), True
        self.air = self.walls = self.set_c + self.offset  # preheated
        if spec.get("starts_off", False):
            self.on, self.air, self.walls = False, room_c, room_c
        self.heating = False
        self.volume, self.vent = spec["volume_l"] / 1000, spec["vent_l_per_s_at_100k"] / 1000
        self.steam = ROOM_VAPOUR_PA * 0.018015 / (8.314 * (room_c + 273.15))  # kg per m3
        self.room_steam = self.steam
        self.joules_in = self.joules_lost = 0.0

    def vapour_pa(self):
        return self.steam * 8.314 * (self.air + 273.15) / 0.018015

    def step(self, dt, door_open, food_air_w, food_walls_w, steam_w):
        target = self.set_c + self.offset
        if self.air < target - self.band:
            self.heating = True
        elif self.air > target + self.band:
            self.heating = False
        heat = self.power if self.heating and self.on else 0.0
        link = self.g_link * (self.walls - self.air)
        loss = self.g_loss * (self.walls - self.room)
        door = self.g_door * (self.air - self.room) if door_open else 0.0
        self.walls += dt * (heat - link - loss - food_walls_w) / self.c_walls
        self.air += dt * (link - door - food_air_w) / self.c_air
        flow = self.vent * math.sqrt(max(self.air - self.room, 0.0) / 100) + (0.05 if door_open else 0.0)
        self.steam += dt * (steam_w / LATENT - flow * (self.steam - self.room_steam)) / self.volume
        self.joules_in += dt * heat
        self.joules_lost += dt * (loss + door)

    def stored_joules(self):
        return self.c_walls * self.walls + self.c_air * self.air


def make_food(spec, cell):
    hollow = spec.get("cavity_diameter_in", 0.0)
    return Food(spec["diameter_in"] / 2 * INCH, spec["length_in"] * INCH, f_to_c(spec["start_f"]),
                spec["k_w_mk"], spec["density_kg_m3"], spec["cp_j_kgk"], r_in=hollow / 2 * INCH,
                wetness=spec["wetness"], cavity_factor=spec.get("cavity_factor", 0.0), cell=cell)


def merged_events(script, version):
    """Timeline and actions in time order. At the same minute the timeline comes first."""
    events = [dict(e, source="timeline") for e in script["timeline"]]
    events += [dict({"who": script["cook"], "hidden": False}, **a, source="action")
               for a in script["versions"][version]["actions"]]
    return sorted(events, key=lambda e: to_minutes(e["at"]))


def effects_of(event):
    effect = event.get("effect") or []
    return effect if isinstance(effect, list) else [effect]


def hidden_shape(x):
    """How a hidden effect is spread over its period (x from 0 to 1). Averages 1.

    It grows smoothly over the first 15%, then fades smoothly to nothing. A later peak would let the middle of a
    roast warm up and then cool again while everything around it was hotter.
    """
    rise = 0.15
    return 1 - math.cos(math.pi * x / rise) if x < rise else 1 + math.cos(math.pi * (x - rise) / (1 - rise))


def find_anchor(script, clock, thermometer):
    for a in script["anchors"]:
        if a["at"] == clock and a["thermometer"] == thermometer:
            return a
    raise ValueError(f"an unexplained effect needs a story reading from {thermometer!r} at {clock}")


def simulate(script, version, noise_f=None, seed=None, cell=0.003, max_dt=2.0, physics_only=False):
    """Run one version. Returns rows (one a minute), events, and an energy ledger.

    physics_only leaves out any unexplained effect, to show what physics alone gives.
    """
    events = merged_events(script, version)
    start = to_minutes(script["start"])
    end = max(to_minutes(e["at"]) for e in events if any(x["type"] == "serve" for x in effects_of(e)))
    room = f_to_c(script["kitchen"]["room_f"])
    rest_h = script["kitchen"]["counter_h_w_m2k"]
    oven_h = script["cooker"]["h_conv_w_m2k"]
    foods = {f["id"]: make_food(f, cell) for f in script["food"]}
    sensors = {}
    for n, spec in enumerate(script["thermometers"]):
        sensor_seed = script["seed"] if seed is None else seed
        sensors[spec["id"]] = {
            "spec": spec, "depth": spec["depth_in"] * INCH, "lag": spec["lag_s"], "until": -1,
            "on": spec["in_use_from_start"], "value": f_to_c(script["food"][0]["start_f"]),
            "noise": np.random.default_rng([sensor_seed, n]).normal(size=end - start + 1)}
    per_minute = max(1, math.ceil(60 / min([max_dt] + [f.max_step for f in foods.values()])))
    dt = 60.0 / per_minute
    # Everything that changes during the cook, so that a stretch of it can be tried and repeated.
    now = SimpleNamespace(
        oven=Oven(script["cooker"], room), foods=foods, sensors=sensors, door_seconds=0.0, hidden={},
        place={f["id"]: f.get("starts_in", "counter") for f in script["food"]}, tented={i: False for i in foods}, from_oven=0.0,
        **{k: {i: 0.0 for i in foods} for k in ("to_food", "steam", "unexplained")})
    ledger = {"oven_start": now.oven.stored_joules(), "food_start": {i: f.stored_joules() for i, f in foods.items()},
              "fields": {i: [] for i in foods}, "unexplained_effects": []}
    rows = []

    def tip_c(now, s):
        return s["value"] if s["lag"] else now.foods[s["spec"]["food"]].at_depth_c(s["depth"])

    def apply_events(now, minute):
        for event in events:
            if to_minutes(event["at"]) - start != minute:
                continue
            for x in effects_of(event):
                kind = x["type"]
                if kind == "put_in":
                    now.place[x["food"]] = "oven"
                elif kind == "take_out":
                    now.place[x["food"]], now.tented[x["food"]] = "counter", x.get("tent", False)
                elif kind == "door_open":
                    now.door_seconds = x["seconds"]
                elif kind == "oven_on":
                    now.oven.on, now.oven.set_c = True, f_to_c(x["set_f"])
                elif kind == "oven_off":
                    now.oven.on = False
                elif kind == "move_thermometer":
                    now.sensors[x["thermometer"]]["depth"] = x["depth_in"] * INCH
                elif kind == "thermometer_off":
                    now.sensors[x["thermometer"]]["on"] = False
                elif kind == "spot_check":
                    now.sensors[x["thermometer"]]["until"] = minute + x.get("minutes", 1)
                elif kind not in ("serve", "mark", "unexplained"):
                    raise ValueError(f"unknown effect {kind!r}")

    def advance(now, minute):
        """One minute of physics."""
        for n in range(per_minute):
            air_w = walls_w = steam_w = 0.0
            for i, food in now.foods.items():
                if now.place[i] == "fridge":
                    continue  # already as cold as the fridge, so nothing changes
                if now.place[i] == "oven":
                    a, w, steam = food.step(dt, now.oven.air, now.oven.walls, oven_h, vapour_pa=now.oven.vapour_pa())
                    air_w += a
                    walls_w += w
                    steam_w += steam
                else:
                    cover = script["kitchen"]["tent_factor"] if now.tented[i] else 1.0
                    a, w, steam = food.step(dt, room, room, rest_h, cover, cover)
                now.to_food[i] += dt * (a + w)
                now.steam[i] += dt * steam
                h = now.hidden.get(i)
                if h and h["from"] <= minute < h["to"]:
                    length = h["to"] - h["from"]
                    x = (minute - h["from"] + (n + 0.5) / per_minute) / length
                    share = h["strength"] * hidden_shape(x) / (length * per_minute)
                    now.unexplained[i] += food.pull_towards(h["reference_c"], share)
            now.oven.step(dt, now.door_seconds > 0, air_w, walls_w, steam_w)
            now.from_oven += dt * (air_w + walls_w)
            now.door_seconds -= dt
            for s in now.sensors.values():
                if s["lag"]:
                    target = now.foods[s["spec"]["food"]].at_depth_c(s["depth"])
                    s["value"] += (target - s["value"]) * (1 - math.exp(-dt / s["lag"]))

    def start_hidden(now, minute, x):
        """Find the size of an unexplained effect by trying the stretch up to the story's reading."""
        until, name, i = to_minutes(x["until"]) - start, x["thermometer"], x["food"]
        anchor = find_anchor(script, x["until"], name)

        def attempt(strength, reference_c):
            trial = copy.deepcopy(now)
            trial.hidden[i] = {"from": minute, "to": until, "strength": strength, "reference_c": reference_c}
            for m in range(minute, until):
                if m > minute:
                    apply_events(trial, m)
                advance(trial, m)
            apply_events(trial, until)
            s = trial.sensors[name]
            return c_to_f(tip_c(trial, s)) + s["spec"]["offset_f"], trial

        plain, alone = attempt(0.0, 0.0)
        if abs(plain - anchor["reads_f"]) <= anchor["tolerance_f"]:
            raise ValueError(f"{x['until']}: ordinary physics meets this reading, so it needs no unexplained effect")
        # A loss pulls towards the coldest point in the food when it starts, a gain towards the hottest.
        field = now.foods[i].t
        reference = float(field.min() if plain > anchor["reads_f"] else field.max())
        sign = 1 if plain > anchor["reads_f"] else -1
        low, high = 0.0, 1.0
        while sign * (attempt(high, reference)[0] - anchor["reads_f"]) > 0:
            low, high = high, high * 2
            if high > 64:
                raise ValueError(f"no believable hidden effect gives {anchor['reads_f']} F at {x['until']}")
        for _ in range(40):
            strength = (low + high) / 2
            reads, trial = attempt(strength, reference)
            if abs(reads - anchor["reads_f"]) < 0.005:
                break
            low, high = (strength, high) if sign * (reads - anchor["reads_f"]) > 0 else (low, strength)
        now.hidden[i] = {"from": minute, "to": until, "strength": strength, "reference_c": reference}

        def profile(state):
            food = state.foods[i]
            return {"middle_f": round(c_to_f(food.at_depth_c(food.r_out)), 1),
                    "half_inch_deep_f": round(c_to_f(food.at_depth_c(0.5 * INCH)), 1),
                    "surface_f": round(c_to_f(food.surface_c()), 1),
                    "average_f": round(c_to_f(state.foods[i].stored_joules() / (2 * float(np.sum(food.heat_capacity)))), 1)}

        joules = trial.unexplained[i] - now.unexplained[i]
        ledger["unexplained_effects"].append({
            "food": i, "from": to_clock(start + minute), "until": x["until"], "cause": "unknown",
            "heat_added_kj": round(joules / 1000, 1), "story_reads_f": anchor["reads_f"],
            "physics_alone_reads_f": round(plain, 1),
            "with_effect_at_end": profile(trial), "physics_alone_at_end": profile(alone)})

    for minute in range(end - start + 1):
        apply_events(now, minute)
        for event in events:
            for x in effects_of(event):
                if x["type"] == "unexplained" and to_minutes(event["at"]) - start == minute and not physics_only:
                    start_hidden(now, minute, x)

        row = {"time": to_clock(start + minute), "minute": minute,
               "cooker_set_f": round(c_to_f(now.oven.set_c)) if now.oven.on else "",
               "cooker_true_f": round(c_to_f(now.oven.air), 1)}
        for i, food in now.foods.items():
            ledger["fields"][i].append(c_to_f(food.t))
            row[f"{i}_coldest_f"] = round(c_to_f(food.coldest_c()), 1)
            row[f"{i}_surface_f"] = round(c_to_f(food.surface_c()), 1)
        for i, s in now.sensors.items():
            sd = s["spec"]["noise_sd_f"] if noise_f is None else noise_f
            shown = c_to_f(tip_c(now, s)) + s["spec"]["offset_f"] + sd * s["noise"][minute]
            row[f"{i}_reads_f"] = round(shown) if s["on"] or minute < s["until"] else ""
        rows.append(row)
        if minute < end - start:
            advance(now, minute)
    ledger.update(oven_end=now.oven.stored_joules(), oven_in=now.oven.joules_in, oven_lost=now.oven.joules_lost,
                  food_end={i: f.stored_joules() for i, f in now.foods.items()}, to_food=now.to_food, steam=now.steam,
                  unexplained=now.unexplained, from_oven=now.from_oven)
    return rows, events, ledger


# ---------------------------------------------------------------- anchors and checks

def when(events, kind=None, tag=None):
    """Clock minute of the first event with this effect type or mark, else None."""
    for e in events:
        for x in effects_of(e):
            if (kind and x["type"] == kind) or (tag and x["type"] == "mark" and x["tag"] == tag):
                return to_minutes(e["at"])
    return None


def slowest_point_peak(fields):
    """The peak temperature of the point that heated least.

    This is not the same as the peak of the coldest point. While meat rests, a corner that was hot earlier
    can be the coldest point, but it has already been cooked.
    """
    return round(float(np.max(fields, axis=0).min()), 1)


def shortest_hold(fields, f):
    """Longest unbroken minutes at f or more, for the point where that is shortest."""
    run = best = np.zeros(fields[0].shape, int)
    for field in fields:
        run = np.where(field >= f, run + 1, 0)
        best = np.maximum(best, run)
    return max(int(best.min()) - 1, 0)


def check_rule(rule, rows, events, fields):
    """Evaluate one automatic rule. Returns (passed, what was found)."""
    kind = rule["type"]
    by_time = {to_minutes(r["time"]): r for r in rows}
    served, out = when(events, "serve"), when(events, "take_out")

    if kind == "all_of":
        results = [check_rule(r, rows, events, fields) for r in rule["rules"]]
        return all(r[0] for r in results), "; ".join(r[1] for r in results)
    if kind == "peak_coldest_at_least":
        peak = slowest_point_peak(fields[rule["food"]])
        return peak >= rule["f"], f"slowest-heating point peaked at {peak} F"
    if kind == "every_point_held":
        held, peak = shortest_hold(fields[rule["food"]], rule["f"]), slowest_point_peak(fields[rule["food"]])
        return held >= rule["minutes"] and served - out >= rule["minutes"], \
            f"every point held {rule['f']} F for at least {held} min (slowest peaked at {peak} F), rested {served - out} min"
    if kind == "peak_coldest_between":
        peak = slowest_point_peak(fields[rule["food"]])
        return rule["low_f"] <= peak <= rule["high_f"], f"slowest-heating point peaked at {peak} F"
    if kind == "served_near":
        return abs(served - to_minutes(rule["time"])) <= rule["minutes"], f"served at {to_clock(served)}"
    if kind == "coldest_at_serving_at_least":
        cold = by_time[served][f"{rule['food']}_coldest_f"]
        return cold >= rule["f"], f"coldest point was {cold} F when served"
    if kind == "rested_at_least":
        return served - out >= rule["minutes"], f"rested {served - out} min"
    if kind == "kept_warm":
        low = min(by_time[m][f"{rule['food']}_coldest_f"] for m in range(to_minutes(rule["after"]), served + 1))
        return low >= rule["f"], f"coldest point was never below {low} F from {rule['after']} until serving"
    if kind == "reading_true_at_take_out":
        row = by_time[out]
        shown = [row[f"{t}_reads_f"] for t in rule["thermometers"] if row[f"{t}_reads_f"] != ""]
        cold = row[f"{rule['food']}_coldest_f"]
        return bool(shown) and max(abs(s - cold) for s in shown) <= rule["within_f"], \
            f"at take-out the display said {shown}, the coldest point was {cold} F"
    if kind == "thermometers_agree":
        a, b = (f"{t}_reads_f" for t in rule["thermometers"])
        for m in range(to_minutes(rule["after"]), out + 1):
            r = by_time[m]
            if r[a] != "" and r[b] != "" and abs(r[a] - r[b]) <= rule["within_f"]:
                return True, f"{r[a]} F and {r[b]} F at {r['time']}"
        return False, "never compared and in agreement before take-out"
    if kind == "mark_by":
        at = when(events, tag=rule["tag"])
        return at is not None and at <= to_minutes(rule["time"]), \
            f"{rule['tag']}: " + ("never" if at is None else to_clock(at))
    if kind == "served_near_promise":
        for e in events:
            for x in effects_of(e):
                if x["type"] == "mark" and x["tag"] == rule["tag"]:
                    late = served - to_minutes(x["dinner"])
                    return abs(late) <= rule["minutes"], f"promised {x['dinner']}, served {to_clock(served)}"
        return False, "no new time was worked out"
    if kind == "mark_near_serving":
        at = when(events, tag=rule["tag"])
        return at is not None and 0 <= served - at <= rule["minutes"], \
            f"{rule['tag']}: " + ("never" if at is None else f"{served - at} min before serving")
    if kind == "trips_have_a_job":
        trips = [e for e in events if e.get("trip")]
        idle = [e["at"] for e in trips if all(x["type"] in ("spot_check", "door_open") for x in effects_of(e))]
        return not idle, f"{len(trips)} trips, {len(idle)} with nothing to do"
    raise ValueError(f"unknown rule {kind!r}")


def evaluate(script, version, rows, events, fields, unexplained=()):
    by_time = {r["time"]: r for r in rows}
    anchors = []
    for a in script["anchors"]:
        value = by_time[a["at"]][f"{a['thermometer']}_reads_f"]
        anchors.append(dict(a, simulated_f=value, passed=value != "" and abs(value - a["reads_f"]) <= a["tolerance_f"]))
    checks = []
    for c in script["checks"]:
        if c["kind"] == "auto":
            passed, found = check_rule(c["rule"], rows, events, fields)
            checks.append({"quote": c["quote"], "passed": passed, "expected": c["expected"][version], "found": found})
    result = {"story": script["id"], "version": version, "anchors": anchors, "checks": checks,
              "for_a_person": [c["quote"] for c in script["checks"] if c["kind"] == "human"]}
    if unexplained:
        result["unexplained"] = list(unexplained)
    return result


def write_cook(folder, rows, events, result):
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "temps.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    for name, data in (("events", events), ("result", result)):
        (folder / f"{name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                                             encoding="utf-8", newline="\n")


def load_scripts(folder=HERE / "scripts"):
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(folder).glob("*.json"))}


def main():
    parser = argparse.ArgumentParser(description="Simulate the cooks in scripts/.")
    parser.add_argument("--story", default="", help="only stories whose name contains this")
    parser.add_argument("--noise", type=float, help="sensor noise in F (default: from the script)")
    parser.add_argument("--seed", type=int, help="noise seed (default: from the script)")
    parser.add_argument("--out", type=Path, default=HERE / "cooks")
    args = parser.parse_args()
    for name, script in load_scripts().items():
        if args.story not in name:
            continue
        for version in script["versions"]:
            rows, events, ledger = simulate(script, version, args.noise, args.seed)
            result = evaluate(script, version, rows, events, ledger["fields"], ledger["unexplained_effects"])
            write_cook(args.out / name / version, rows, events, result)
            print(f"\n{name} / {version}")
            for a in result["anchors"]:
                print(f"  anchor {'met ' if a['passed'] else 'MISS'} {a['at']} story {a['reads_f']} F, "
                      f"simulated {a['simulated_f']} F")
            for u in result.get("unexplained", []):
                print(f"  UNEXPLAINED {u['heat_added_kj']} kJ in the {u['food']}, {u['from']} to {u['until']}, cause unknown. "
                      f"Physics alone reads {u['physics_alone_reads_f']} F")
            for c in result["checks"]:
                note = "" if c["passed"] == c["expected"] else "  <-- not as expected"
                print(f"  check  {'pass' if c['passed'] else 'FAIL'} {c['quote']} [{c['found']}]{note}")
            for q in result["for_a_person"]:
                print(f"  check  (for a person) {q}")


if __name__ == "__main__":
    main()
