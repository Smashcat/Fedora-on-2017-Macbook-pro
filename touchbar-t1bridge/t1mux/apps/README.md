# Writing a Touch Bar app

An app draws its own picture on the Touch Bar and gets touches back. It is an ordinary program run by your user: no
root, no driver code. `t1mux` must be the selected renderer (`~/t1mux/t1mux.sh on`).

You can hand this file and [t1mux-touch.py](t1mux-touch.py) to an AI and ask for the app you want.

| App | What it shows |
| --- | --- |
| [t1mux-touch.py](t1mux-touch.py) | Touches and a seconds counter. **Start from this one.** |
| [t1mux-stocks.py](t1mux-stocks.py) | Made-up share prices and a scrolling ticker: animation, tapping panels |
| [t1mux-system.py](t1mux-system.py) | CPU, memory, swap, temperature, network and disk, once a second |

Run one with `python3 ~/t1mux/apps/t1mux-touch.py`. To open it from a TouchDeck button, choose **App button** in the
layout editor, or write `{"type": "button", "text": "TOUCH", "app": "python3 ~/t1mux/apps/t1mux-touch.py"}`.

## The canvas

- 2060 x 60 pixels: the whole Touch Bar except BACK, which `t1mux` draws at the left and handles itself.
- Pixels are XRGB8888 (bytes B, G, R, unused), which is Cairo's `FORMAT_RGB24`. Use `stride` for the row length.
- Always use the `width`, `height` and `stride` you are given rather than these numbers.

## Python

Put your app in this folder (`~/t1mux/apps/`) and import the client as `t1mux-touch.py` does.

| Call | Does |
| --- | --- |
| `tb = TouchbarClient()` | connects |
| `surface = tb.acquire_canvas(name, buffers=2)` | takes the Touch Bar |
| `tb.next_event(timeout=seconds)` | the next event, or `None` when the time is up. Raises `EOFError` if `t1mux` is gone |
| `i = surface.take()` | a buffer you may draw in, or `None` if both are still being shown |
| `surface.buffers[i]` | its pixels, a writable `mmap` |
| `surface.submit(i)` | shows it |
| `tb.release()` | gives the Touch Bar back (closing the program does too) |

## Events

| `event` | Other fields | Meaning |
| --- | --- | --- |
| `touch` | `phase` (`down`, `move`, `up`), `slot`, `x`, `y` | `slot` identifies one finger while it is down. `x`, `y` are canvas pixels |
| `free` | `buffer` | you may draw in that buffer again |
| `suspended` | | something else is on screen: stop drawing |
| `resumed` | | you are back: draw again |
| `dismissed` | | BACK was tapped: exit |
| `acquired` | | you have the Touch Bar (nothing to do) |
| `error` | `msg` | `t1mux` refused a message |

## Rules that keep it smooth and easy on the battery

- Wait in `next_event` with a timeout. Never loop without waiting.
- Draw only when something changed, and only while visible.
- Never write to a buffer between `submit` and its `free` event.
- For animation, 30 frames a second is plenty. Draw things that rarely change once, then copy them (as the stocks app
  does with its panels and ticker).
- Do slow work, such as fetching from the internet, in another thread so touches stay responsive.
- Exit on `dismissed`.

## Other languages

Connect a `SOCK_SEQPACKET` Unix socket to `$XDG_RUNTIME_DIR/t1mux.sock`. Each datagram is one JSON object.

1. Send `{"op":"acquire","name":"My app","canvas":true}`.
2. Receive `{"event":"canvas","width":W,"height":H,"stride":S}`.
3. Make 1 to 3 memfds of at least `S*H` bytes, and send `{"op":"buffers"}` with their file descriptors attached
   (`SCM_RIGHTS`).
4. Draw into one, then send `{"op":"frame","buffer":0}` (its position in the list you sent). Wait for
   `{"event":"free","buffer":0}` before drawing in it again.
5. `{"op":"release"}`, or just close the socket, when done.

The events are those above. The reference is the text at the top of [t1mux.py](../t1mux.py).
