# Security policy

## Supported versions

Only the latest release gets fixes. Until the first release, that means the current `master`.
Please check that you can reproduce a problem on it.

## Reporting a vulnerability

Please do not open a public issue for a vulnerability. Use GitHub's private reporting instead:
open a [private report](https://github.com/hyperfocus-studios/roast-command/security/advisories/new). Say what you found, the steps to reproduce it, and which version or
commit you ran.

This is a hobby project, so there is no response-time promise. We will read reports and reply
as soon as we can.

## What is in scope

The server is plain HTTP and is meant for a home network (see the [README](README.md)). It has a
control key in the control link, but no encryption and no accounts. So:

- Anyone on the same network who can read the traffic can see the key. That is how it is
  designed, not a vulnerability. Do not expose the server to the internet.
- In scope, for example: a view link that can change a cook without the key, a way to read or write files
  outside the data folder, a way to run code through the server, or a flaw in how the key is
  checked.
- Out of scope: attacks that need access to the computer running it, or reports that the server
  lacks HTTPS.

## Food safety

A wrong or misleading time or temperature is not a security issue. Report it as a
[normal issue](https://github.com/hyperfocus-studios/roast-command/issues/new/choose). Roast Command is a
planning aid and never decides that food is safe; see
[Safety: roast at your own risk](README.md#safety-roast-at-your-own-risk).
