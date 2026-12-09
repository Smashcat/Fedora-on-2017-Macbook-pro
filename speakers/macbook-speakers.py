#!/usr/bin/env python3
"""Speaker crossover and tone controls for the MacBookPro14,3 built-in speakers.

Each side has a tweeter and a woofer with nothing to separate the frequencies,
so this adds a 2 kHz Linkwitz-Riley (LR4) crossover in PipeWire, followed by
adjustable bass, mid and treble.

Run as your normal user, not with sudo:

  python3 macbook-speakers.py install   turn it on, now and at login
  python3 macbook-speakers.py tune      adjust the sound by ear and save it
  python3 macbook-speakers.py remove    turn it off and go back to plain stereo
  python3 macbook-speakers.py status    show what is active

"run" is used by the background service: it switches to plain stereo while
headphones are plugged in, because they share the output with the speakers.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time

CARD = "alsa_card.pci-0000_00_1f.3"
SPEAKER_PROFILE = "output:analog-surround-40+input:analog-stereo"
HEADPHONE_PROFILE = "output:analog-stereo+input:analog-stereo"
SINK_PREFIX = "alsa_output.pci-0000_00_1f.3."
SPEAKER_SINK = SINK_PREFIX + "analog-surround-40"
HEADPHONE_SINK = SINK_PREFIX + "analog-stereo"
NODE = "macbook_speaker_crossover"
CROSSOVER_HZ = 2000
Q = 0.7071  # two cascaded Butterworth sections make a Linkwitz-Riley 4th order

# Tone controls, applied before the crossover: name -> (PipeWire filter, Hz, Q)
BANDS = {
    "bass": ("bq_lowshelf", 220, 0.707),
    "mid": ("bq_peaking", 800, 0.8),
    "treble": ("bq_highshelf", 6000, 0.707),
}
LIMIT = 6  # largest boost or cut, in dB
# Below this the speakers cannot reproduce much; it is cut whenever tone controls are in use.
RUMBLE_HZ, RUMBLE_OFF_HZ = 70, 5
PRESETS = {
    "0": ("Crossover only", {"bass": 0, "mid": 0, "treble": 0}),
    "1": ("Warmer", {"bass": 5, "mid": 0, "treble": 0}),
    "2": ("Clearer", {"bass": 0, "mid": -1, "treble": 4}),
    "3": ("Fuller", {"bass": 5, "mid": -2, "treble": 3}),
}
DEFAULT_TONE = PRESETS["3"][1]

HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".config/pipewire/filter-chain.conf.d/macbook-speakers.conf")
SETTINGS = os.path.join(HOME, ".config/macbook-speakers/tone.json")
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


def headroom(tone):
    """How far (dB) to lower everything so that the boosts cannot cause clipping.

    Bass and treble are far apart, but the mid control overlaps both.
    """
    return max(tone["bass"], tone["treble"], 0) + max(tone["mid"], 0)


def controls(tone, lower_by=None):
    """The adjustable filter settings, as {"node:control": value}."""
    preamp = 10 ** (-(headroom(tone) if lower_by is None else lower_by) / 20)
    values = {}
    for side in "LR":
        values[f"in{side}:Gain 1"] = values[f"in{side}:Gain 2"] = round(preamp, 4)
        values[f"rumble{side}:Freq"] = float(RUMBLE_HZ if any(tone.values()) else RUMBLE_OFF_HZ)
        for band in BANDS:
            values[f"{band}{side}:Gain"] = float(tone[band])
    return values


def config(tone, lower_by=None):
    """PipeWire filter: left/right tweeter then left/right woofer out.

    It takes four channels in, because apps can address the "rear" channels of
    the four-channel device (the Settings speaker test does) and hang if the
    filter has nowhere to connect them. Rear is added to the same side's front.
    """
    values = controls(tone, lower_by)
    nodes, links = [], []

    def node(name, label, **fixed):
        settings = {key.split(":")[1]: value for key, value in values.items() if key.split(":")[0] == name}
        body = " ".join(f'"{key}" = {value}' for key, value in {**fixed, **settings}.items())
        nodes.append(f"{{ type = builtin name = {name} label = {label} control = {{ {body} }} }}")

    def link(source, target):
        links.append(f'{{ output = "{source}:Out" input = "{target}:In" }}')

    for side in "LR":
        node(f"in{side}", "mixer")
        node(f"rumble{side}", "bq_highpass", Q=0.707)
        link(f"in{side}", f"rumble{side}")
        last = f"rumble{side}"
        for band, (label, freq, q) in BANDS.items():
            node(f"{band}{side}", label, Freq=freq, Q=q)
            link(last, f"{band}{side}")
            last = f"{band}{side}"
        for kind, label in (("hp", "bq_highpass"), ("lp", "bq_lowpass")):
            for stage in "12":
                node(f"{kind}{stage}{side}", label, Freq=CROSSOVER_HZ, Q=Q)
            link(last, f"{kind}1{side}")
            link(f"{kind}1{side}", f"{kind}2{side}")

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
        node.name = "{NODE}"
        media.class = Audio/Sink
        audio.position = [ FL FR RL RR ]
        filter.smart = true
        filter.smart.name = "macbook-speaker-crossover"
        filter.smart.target = {{ node.name = "{SPEAKER_SINK}" }}
      }}
      playback.props = {{
        node.name = "{NODE}.out"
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


def saved_tone():
    """The saved bass/mid/treble, or the default if nothing usable is saved."""
    try:
        with open(SETTINGS) as f:
            data = json.load(f)
        return {band: max(-LIMIT, min(LIMIT, int(data[band]))) for band in BANDS}
    except (OSError, ValueError, KeyError, TypeError):
        return dict(DEFAULT_TONE)


def describe(tone):
    name = next((title for title, values in PRESETS.values() if values == tone), "Your own")
    return f"{name}: " + "  ".join(f"{band} {tone[band]:+d}" for band in BANDS)


def install():
    if card_state() is None:
        sys.exit(f"Sound card {CARD} not found. Is the audio driver installed?")
    tone = saved_tone()
    write(CONFIG, config(tone))
    write(SERVICE, SERVICE_TEXT)
    os.makedirs(os.path.dirname(PROGRAM), exist_ok=True)
    if os.path.abspath(__file__) != PROGRAM:
        shutil.copyfile(os.path.abspath(__file__), PROGRAM)
    systemctl("daemon-reload")
    systemctl("enable", "filter-chain.service", SERVICE_NAME)
    systemctl("restart", "filter-chain.service", SERVICE_NAME)
    print("Speaker crossover installed and running.")
    print(describe(tone))
    print("To adjust the sound, run this again with: tune")


def filter_id():
    for item in json.loads(run_command("pw-dump")):
        if (item.get("info") or {}).get("props", {}).get("node.name") == NODE:
            return str(item["id"])
    sys.exit("The speaker filter is not running. Try: install")


def set_live(node, values):
    params = " ".join(f'"{key}" {value}' for key, value in values.items())
    run_command("pw-cli", "set-param", node, "Props", "{ params = [ " + params + " ] }")


def restart_filter(text):
    write(CONFIG, text)
    systemctl("restart", "filter-chain.service")
    time.sleep(2)


def even_out_levels():
    """Offer to level the four channels: "rear" is really the woofers."""
    levels = [int(part.split("/")[0].split(":")[-1]) for part in
              pactl("get-sink-volume", SPEAKER_SINK).split("\n")[0].removeprefix("Volume: ").split(",")]
    if len(levels) != 4 or max(levels) - min(levels) <= max(levels) * 0.02:
        return
    print('\nThe four speakers are not at the same level (check "Fade" and "Balance" in sound settings).')
    print("The rear channels are really the woofers, so this changes the tone.")
    if input("Set all four to the same level? [Y/n] ").strip().lower() in ("", "y", "yes"):
        pactl("set-sink-volume", SPEAKER_SINK, str(max(levels)))


def tune():
    if not os.path.exists(CONFIG):
        sys.exit("Run install first.")
    if card_state() != (SPEAKER_PROFILE, False):
        sys.exit("Unplug the headphones first, then check with: status")
    even_out_levels()

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGHUP, stop)
    signal.signal(signal.SIGTERM, stop)

    original = saved_tone()
    tone = dict(original)
    keep = original
    # While comparing, everything is lowered by the same amount so that louder does not seem better.
    def level(current):
        return max(LIMIT, headroom(current))

    try:
        restart_filter(config(tone, level(tone)))
        node = filter_id()
        print("\nPlay some music. It is a little quieter while tuning, so turn the volume up if you like.")
        for key, (title, values) in PRESETS.items():
            print(f"  {key}   {title:16s}" + "  ".join(f"{band} {values[band]:+d}" for band in BANDS))
        print("  b+ b- m+ m- t+ t-   change bass, mid or treble by 1 dB")
        print("  s   save and finish")
        print("  q   finish without saving")
        while True:
            print(f"\nNow playing - {describe(tone)}")
            answer = input("Choice (then Enter): ").strip().lower()
            if answer == "q":
                break
            if answer == "s":
                keep = tone
                break
            if answer in PRESETS:
                tone = dict(PRESETS[answer][1])
            elif len(answer) == 2 and answer[0] in "bmt" and answer[1] in "+-":
                band = {"b": "bass", "m": "mid", "t": "treble"}[answer[0]]
                tone[band] = max(-LIMIT, min(LIMIT, tone[band] + (1 if answer[1] == "+" else -1)))
            else:
                continue
            set_live(node, controls(tone, level(tone)))
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        if keep is not original:
            write(SETTINGS, json.dumps(keep) + "\n")
        restart_filter(config(keep))
        print(f"{'Saved' if keep is not original else 'Unchanged'} - {describe(keep)}")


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
    print(f"Tone: {describe(saved_tone())}")


if __name__ == "__main__":
    commands = {"install": install, "tune": tune, "remove": remove, "status": status, "run": run}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    if os.getuid() == 0:
        sys.exit("Run this as your normal user, without sudo.")
    sys.stdout.reconfigure(line_buffering=True)
    os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    commands[sys.argv[1]]()
