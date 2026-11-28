#!/usr/bin/env python3
"""GitHub device-code login for gh that needs no key presses (for headless use).
Prints CODE <user code>; after the user approves at github.com/login/device, saves the token into gh."""
import json, subprocess, sys, time, urllib.parse, urllib.request

CID = "178c6fc778ccc68e1d6a"  # GitHub CLI's public OAuth app id


def post(url, data):
    req = urllib.request.Request(url, urllib.parse.urlencode(data).encode(), {"Accept": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=20))


d = post("https://github.com/login/device/code", {"client_id": CID, "scope": "repo workflow read:org gist"})
print("CODE", d["user_code"], flush=True)
interval, deadline = d.get("interval", 5), time.time() + d.get("expires_in", 900)
while time.time() < deadline:
    time.sleep(interval)
    r = post("https://github.com/login/oauth/access_token",
             {"client_id": CID, "device_code": d["device_code"],
              "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
    if "access_token" in r:
        subprocess.run(["gh", "auth", "login", "-h", "github.com", "--with-token"],
                       input=r["access_token"].encode(), check=True)
        subprocess.run(["gh", "auth", "setup-git"], check=True)
        print("LOGGED_IN", flush=True)
        sys.exit(0)
    if r.get("error") == "slow_down":
        interval += 5
    elif r.get("error") != "authorization_pending":
        print("ERROR", r, flush=True)
        sys.exit(1)
print("EXPIRED", flush=True)
