#!/usr/bin/env python3
"""Make snd_hda_macbookpro redo its hardware setup before the first stream after
the machine has slept. Edits cirrus_apple.h in place. GPL-2.0, like that driver."""
import re
import sys

path = sys.argv[1]
src = open(path).read()

def sub(pattern, repl, what):
    global src
    n = len(re.findall(pattern, src))
    if n != 1:
        sys.exit(f"{what}: expected 1 match, found {n}")
    src = re.sub(pattern, lambda m: repl(m), src)

HELPERS = """static int cs_8409_boot_setup(struct hda_codec *codec);

/* Time asleep when the hardware was last set up. These Macs have one such codec. */
static s64 cs_8409_setup_sleep_offset;

/* Total time asleep so far: CLOCK_BOOTTIME counts sleep, CLOCK_MONOTONIC does not. */
static s64 cs_8409_sleep_offset(void)
{
	return ktime_get_boottime_ns() - ktime_get_ns();
}

/* The chips lose their setup when the Mac sleeps, so redo the boot setup before
 * the next stream. The caller holds i2ccodeblock_lock.
 */
static void cs_8409_setup_again_after_sleep(struct hda_codec *codec)
{
	struct cs8409_apple_spec *spec = codec->spec;
	s64 now = cs_8409_sleep_offset();

	/* Signed: with no sleep yet the offset can read slightly below zero. */
	if (now - cs_8409_setup_sleep_offset < NSEC_PER_SEC)
		return;
	codec_info(codec, "slept since last setup, configuring audio again\\n");
	if (cs_8409_boot_setup(codec) < 0) {
		codec_err(codec, "audio setup after sleep failed\\n");
		return;
	}
	cs_8409_setup_sleep_offset = now;
	spec->headset_phase = 2;
	spec->play_init = 0;
	spec->capture_init = 0;
	spec->play_init_count = 0;
	spec->capture_init_count = 0;
}

"""

sub(r"static int cs_8409_playback_pcm_prepare\(struct hda_pcm_stream \*hinfo,(?=[^;{]*\{)",
    lambda m: HELPERS + m.group(0), "helpers")

sub(r"// try full outer function lock for the moment\n[ \t]*mutex_lock\(&spec->i2ccodeblock_lock\);\n",
    lambda m: m.group(0) + "\n\tcs_8409_setup_again_after_sleep(codec);\n", "playback")

sub(r"\n[ \t]*cs_8409_pcm_capture_pre_prepare_hook\(hinfo, codec, stream_tag, format, substream,",
    lambda m: "\n\tmutex_lock(&spec->i2ccodeblock_lock);\n"
              "\tcs_8409_setup_again_after_sleep(codec);\n"
              "\tmutex_unlock(&spec->i2ccodeblock_lock);\n" + m.group(0), "capture")

sub(r"// update the headset phase\n[ \t]*spec->headset_phase = 2;\n",
    lambda m: m.group(0) + "\tcs_8409_setup_sleep_offset = cs_8409_sleep_offset();\n", "probe")

open(path, "w").write(src)
print("patched", path)
