#!/usr/bin/env python3
"""Speaker crossover for the MacBookPro14,3 built-in speakers.

Each side has a tweeter and a woofer with nothing to separate the frequencies,
so this adds a 2 kHz Linkwitz-Riley (LR4) crossover in PipeWire.

Run as your normal user, not with sudo:

  python3 macbook-speakers.py install   turn the crossover on, now and at login
  python3 macbook-speakers.py remove    turn it off and go back to plain stereo
  python3 macbook-speakers.py status    show what is active

"run" is used by the background service: it switches to plain stereo while
headphones are plugged in, because they share the output with the speakers.
"""
import os
import shutil
import subprocess
import sys
import time

CARD = "alsa_card.pci-0000_00_1f.3"
SPEAKER_PROFILE = "output:analog-surround-40+input:analog-stereo"
HEADPHONE_PROFILE = "output:analog-stereo+input:analog-stereo"
SINK_PREFIX = "alsa_output.pci-0000_00_1f.3."
SPEAKER_SINK = SINK_PREFIX + "analog-surround-40"
HEADPHONE_SINK = SINK_PREFIX + "analog-stereo"
CROSSOVER_HZ = 2000
Q = 0.7071  # two cascaded Butterworth sections make a Linkwitz-Riley 4th order

HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".config/pipewire/filter-chain.conf.d/macbook-speakers.conf")
PROGRAM = os.path.join(HOME, ".local/share/macbook-speakers/macbook-speakers.py")
SERVICE_NAME = "macbook-speakers.service"
SERVICE = os.path.join(HOME, ".config/systemd/user", SERVICE_NAME)

SERVICE_TEXT = """[Unit]
Description=MacBook speaker crossover: use plain stereo while headphones are plugged in
After=pipewire-pulse.service wireplumber.service filter-chain.service
Wants=filter-chain.service

[Service]
ExecStart=/usr/bin/python3 -I %h/.local/share/macbook-speakers/macbook-speakers.py run
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
"""


def config():
    """PipeWire filter: left/right tweeter then left/right woofer out.

    It takes four channels in, because apps can address the "rear" channels of
    the four-channel device (the Settings speaker test does) and hang if the
    filter has nowhere to connect them. Rear is added to the same side's front.
    """
    nodes = ["{ type = builtin name = inL label = mixer }", "{ type = builtin name = inR label = mixer }"]
    links = []
    for side in "LR":
        for kind, label in (("hp", "bq_highpass"), ("lp", "bq_lowpass")):
            for stage in "12":
                nodes.append(f"{{ type = builtin name = {kind}{stage}{side} label = {label} "
                             f"control = {{ Freq = {CROSSOVER_HZ} Q = {Q} }} }}")
            links.append(f'{{ output = "in{side}:Out" input = "{kind}1{side}:In" }}')
            links.append(f'{{ output = "{kind}1{side}:Out" input = "{kind}2{side}:In" }}')
    joined_nodes = "\n          ".join(nodes)
    joined_links = "\n          ".join(links)
    return f"""# Installed by macbook-speakers.py. Remove it with: macbook-speakers.py remove
context.modules = [
  {{ name = libpipewire-module-filter-chain
    args = {{
      node.description = "MacBook speaker crossover"
      filter.graph = {{
        nodes = [
          {joined_nodes}
        ]
        links = [
          {joined_links}
        ]
        inputs = [ "inL:In 1" "inR:In 1" "inL:In 2" "inR:In 2" ]
        outputs = [ "hp2L:Out" "hp2R:Out" "lp2L:Out" "lp2R:Out" ]
      }}
      capture.props = {{
        node.name = "macbook_speaker_crossover"
        media.class = Audio/Sink
        audio.position = [ FL FR RL RR ]
        filter.smart = true
        filter.smart.name = "macbook-speaker-crossover"
        filter.smart.target = {{ node.name = "{SPEAKER_SINK}" }}
      }}
      playback.props = {{
        node.name = "macbook_speaker_crossover.out"
        audio.position = [ FL FR RL RR ]
        node.passive = true
        stream.dont-remix = true
        node.dont-fallback = true
        # Wait while headphones are in use, instead of giving up on the filter.
        node.linger = true
      }}
    }}
  }}
]
"""


def run_command(*args, check=True):
    return subprocess.run(args, capture_output=True, text=True, check=check,
                          env={**os.environ, "LC_ALL": "C.UTF-8"}).stdout.strip()


def pactl(*args):
    return run_command("pactl", *args)


def systemctl(*args, check=True):
    return run_command("systemctl", "--user", *args, check=check)


def card_state():
    """Return (active profile, headphones plugged in), or None if the card is missing."""
    for block in pactl("list", "cards").split("Card #"):
        if f"Name: {CARD}\n" not in block:
            continue
        profile = block.split("Active Profile: ", 1)[1].split("\n", 1)[0].strip()
        plugged = any(line.strip().startswith("analog-output-headphones:") and line.rstrip().endswith(", available)")
                      for line in block.splitlines())
        return profile, plugged
    return None


def set_profile(profile, sink):
    """Switch the card, keeping the built-in output as default if it was before."""
    was_builtin = pactl("get-default-sink").startswith(SINK_PREFIX)
    pactl("set-card-profile", CARD, profile)
    if not was_builtin:
        return
    for _ in range(30):
        if any(line.split("\t")[1] == sink for line in pactl("list", "short", "sinks").splitlines()):
            pactl("set-default-sink", sink)
            return
        time.sleep(0.1)


def apply():
    state = card_state()
    if state is None:
        return
    profile, plugged = state
    # Leave alone any other profile that was chosen by hand.
    if plugged and profile == SPEAKER_PROFILE:
        set_profile(HEADPHONE_PROFILE, HEADPHONE_SINK)
        print("Headphones plugged in: plain stereo")
    elif not plugged and profile == HEADPHONE_PROFILE:
        set_profile(SPEAKER_PROFILE, SPEAKER_SINK)
        print("Speakers: four channels with crossover")


def run():
    events = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, text=True,
                              env={**os.environ, "LC_ALL": "C.UTF-8"})
    apply()
    for line in events.stdout:
        if " on card " in line:
            apply()
    sys.exit("Lost the connection to PipeWire")  # systemd starts us again


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def install():
    if card_state() is None:
        sys.exit(f"Sound card {CARD} not found. Is the audio driver installed?")
    write(CONFIG, config())
    write(SERVICE, SERVICE_TEXT)
    os.makedirs(os.path.dirname(PROGRAM), exist_ok=True)
    if os.path.abspath(__file__) != PROGRAM:
        shutil.copyfile(os.path.abspath(__file__), PROGRAM)
    systemctl("daemon-reload")
    systemctl("enable", "filter-chain.service", SERVICE_NAME)
    systemctl("restart", "filter-chain.service", SERVICE_NAME)
    print("Speaker crossover installed and running.")


def remove():
    systemctl("disable", "--now", SERVICE_NAME, check=False)
    for path in (SERVICE, CONFIG):
        if os.path.exists(path):
            os.remove(path)
    shutil.rmtree(os.path.dirname(PROGRAM), ignore_errors=True)
    others = os.path.isdir(os.path.dirname(CONFIG)) and os.listdir(os.path.dirname(CONFIG))
    if others:
        systemctl("restart", "filter-chain.service", check=False)
    else:
        systemctl("disable", "--now", "filter-chain.service", check=False)
    systemctl("daemon-reload")
    state = card_state()
    if state and state[0] == SPEAKER_PROFILE:
        set_profile(HEADPHONE_PROFILE, HEADPHONE_SINK)
    print("Speaker crossover removed.")


def status():
    for unit in ("filter-chain.service", SERVICE_NAME):
        print(f"{unit}: {systemctl('is-active', unit, check=False)}")
    state = card_state()
    if state:
        print(f"Profile: {state[0]}")
        print(f"Headphones plugged in: {'yes' if state[1] else 'no'}")
    print(f"Default output: {pactl('get-default-sink')}")


if __name__ == "__main__":
    commands = {"install": install, "remove": remove, "status": status, "run": run}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    if os.getuid() == 0:
        sys.exit("Run this as your normal user, without sudo.")
    sys.stdout.reconfigure(line_buffering=True)
    os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    commands[sys.argv[1]]()
