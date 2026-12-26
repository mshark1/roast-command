# Self-hosting Roast Command

Run it on a home server, a NAS or a spare PC so the dashboard is always there. Two ways: Docker, or plain
Python. Roast Command speaks plain HTTP and is meant for your home network, so keep it off the internet
(see "Network and TLS").

**Docker support is experimental in this release.** It works in the tests listed at the end, but it has had
little use, and there is no published image: you build it yourself from this checkout.

## With Docker (compose)

```
git clone https://github.com/mshark1/roast-command.git
cd roast-command
cat > .env <<EOF
ROAST_KEY=$(openssl rand -hex 16)
TZ=America/Los_Angeles
EOF
docker compose up -d --build
```

`ROAST_KEY` is the control key (see below). `TZ` is your own time zone
([list](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones)). Set it: the container otherwise runs
on UTC, so alert times are announced in UTC (a 2:23 PM Pacific pull as 10:23 PM) and a dinner finished at
8 PM on Dec 25 is recorded under Dec 26.

Open <http://localhost:8433/>. This is the mode with no hardware: you type readings in. For a simulated cook
instead, swap in the `--demo` line that is commented out in `compose.yaml` (it saves nothing to your cooks).

By default `compose.yaml` publishes the port on `127.0.0.1`, so only the machine itself can reach it. To use it
from your phone or TV, change the port line to the machine's LAN address, for example
`"192.168.1.20:8433:8433"`. Phones must be on the same Wi-Fi. Do not use plain `"8433:8433"`: on Linux, Docker
publishes it on every interface and bypasses the `ufw` firewall.

Without compose:

```
docker build -t roast-command .
docker run -d --name roast -p 127.0.0.1:8433:8433 -v roast-data:/data -e TZ=America/Los_Angeles roast-command \
    --data /data/cooks --allow-sleep --key "your-key"
docker run --rm -p 127.0.0.1:8433:8433 roast-command --demo       # demo only
```

The image is Python 3.14 (slim), runs as a non-root user, and has a health check on `/api/state`. Its
arguments are the server's own (`docs/SERVER.md`): what you pass after the image name replaces the default
`--data /data/cooks --allow-sleep`. Without compose, pass your time zone with `-e TZ=...` as above.

## With plain Python

```
python -m pip install -r requirements.txt
python -m roastcmd.server --open                 # typed readings
python -m roastcmd.server --host 127.0.0.1       # this machine only
```

Python 3.14 is what it is developed and tested on. Cooks go in `data/cooks/` in the checkout.

## The control key

Anyone with the view link sees the cook; the control key lets you change it. The server makes a new random key
on every start, unless you pass `--key`. In a container that means:

* With no `ROAST_KEY`, every restart (and every `docker compose up` that recreates the container) gives a new
  key, and the bookmark on your phone stops working. Read the new link in `docker compose logs`
  (`control: http://...?key=...`). The address in that line is the container's own, so use your host's
  address and port with the same `?key=`.
* With `ROAST_KEY` set in `.env`, the key stays the same. The key is then visible to anyone who can run
  `docker inspect` on the host (it shows environment variables; reading the key from a file instead would be a
  follow-up), and `.env` is in `.gitignore` and `.dockerignore`, so it is not committed or put in the image.
* Pick something long and random (`openssl rand -hex 16`). It also travels in the clear over HTTP.

## Where your data lives

Everything is in the Docker volume `roast-data`, mounted at `/data`:

| Path in the container | What |
|---|---|
| `/data/cooks/` | one folder per cook (readings, plan, notes) |
| `/data/radio/` | the radio log and probe assignments (live radio only) |
| `/data/probes.json` | your probe map (live radio only) |

Where the volume is on disk is the host's business (`docker volume inspect`). Use `docker compose down`, never
`down -v`, because `-v` deletes the volume with your cooks.

Cooks survive a restart or an update. A restarted server does not carry on a cook by itself: open the past
cooks page (`/cooks.html`) and resume it there.

* **Resume straight after any restart.** Alerts stop until you do.
* **Do not update or restart during a cook** for the same reason.
* `--resume` resumes the latest cook at start-up, but it exits with an error when there are no cooks yet, and
  under `restart: unless-stopped` that would loop. So compose does not use it. Add it by hand (after your
  first cook is saved) only if you want the latest cook picked up automatically.

## Backup and restore

Copy a cook with the app's own export, which checks the file on the way back in
(`docs/SERVER.md`, "Copying a cook to another machine"):

```
docker compose exec roast python -m roastcmd.archive export COOK_ID --data /data/cooks -o /data/cook-COOK_ID.zip
docker compose cp roast:/data/cook-COOK_ID.zip .
docker compose cp cook-COOK_ID.zip roast:/data/
docker compose exec roast python -m roastcmd.archive import /data/cook-COOK_ID.zip --data /data/cooks
```

The zip leaves out the raw radio log unless you add `--raw`. An import never replaces a cook; a taken id gets
a new one. In the container the command line needs `--data /data/cooks`, as above, because its default is a
folder inside the image. To back up everything at once, archive the volume:

```
docker run --rm -v roast-data:/data -v "$PWD":/backup alpine tar czf /backup/roast-data.tgz -C /data .
```

Check the archive before you rely on it: `tar tzf roast-data.tgz | head` should list `./cooks/` and your cook
folders. (The volume is named `roast-data` exactly, so the command above reads the one compose uses.)

Restore into an empty volume with `tar xzf` the other way round. Stop the server while you do it.

## Updating

```
git pull
docker compose up -d --build
```

The volume stays. After the update the key stays the same only if `ROAST_KEY` is set.

## Network and TLS

* Do not publish the port to the internet. There is no login, only the control key, and everything is plain
  HTTP.
* For access from outside the house, use a VPN or a mesh network (WireGuard, Tailscale) to your home
  network rather than opening a port.
* If you want HTTPS inside the house, put a reverse proxy that terminates TLS in front, and keep the container
  on `127.0.0.1` or a private Docker network so only the proxy can reach it. The proxy must forward WebSocket
  connections (the dashboard uses one) and must not cache `/api/` responses. Both are standard options in
  Caddy, nginx and Traefik; this repo ships no proxy configuration, and none was tested.

## The live radio

Reading the probes needs an RTL-SDR dongle and `rtl_433` (`docs/RADIO_SETUP.md`).

* On a Linux host, the container can use the dongle through `devices:` (commented out in `compose.yaml`), but
  the image does not contain `rtl_433`: you would add it to the image yourself. This is not tested.
* On Windows and macOS, Docker Desktop cannot pass USB devices to a container. Run the server on the host with
  plain Python for live cooks, as the README describes.

## What is and is not tested

Tested: the image builds, starts as a non-root user, passes its health check, serves the pages, runs the demo,
and keeps cooks across a container restart (done with Docker 29 on macOS). Not tested: the live radio in a
container, a reverse proxy, other CPU types than the one it was built on, and Windows or Linux hosts. Live cooks
with real probes were tested on Windows 11 only.
