"""Draw the welcome window's characters into addon/AHSnapshot/Welcome.tga (needs Node.js).

    python tools/welcome/build.py

The characters are the dashboard's (tools/dashboard/characters.js). The picture is 512x256: eight cells of 128x128,
the orc above and the dwarf below, each standing on the bottom edge of its cell. Welcome.lua names the cells in this order.
The game finds new files only after a full restart, and changed pictures too: after a change, give the file a new name.
"""

import json
import struct
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CELL = 128
CELLS = [[("orc", "idle", 0), ("orc", "gavel", 1), ("orc", "gavel", 2), ("orc", "laugh", 1)],
         [("dwarf", "idle", 0), ("dwarf", "drink", 2), ("dwarf", "cheer", 0), ("dwarf", "cheer", 2)]]
DUMP = r"""
const src=require('fs').readFileSync(0,'utf8').replace('window.Characters={','window.X={PAL,D,pix};window.Characters={');
global.window={};global.atob=s=>Buffer.from(s,'base64').toString('latin1');eval(src);
const {PAL,D,pix}=window.X,out={pal:PAL};
for(const n of ['orc','dwarf'])out[n]={w:D[n].w,h:D[n].h,poses:D[n].p,px:Array.from(pix(n))};
process.stdout.write(JSON.stringify(out));
"""


def main() -> None:
    source = (ROOT / "tools" / "dashboard" / "characters.js").read_text(encoding="utf-8")
    art = json.loads(subprocess.run(["node", "-e", DUMP], input=source, capture_output=True, text=True, check=True).stdout)
    width, height = CELL * len(CELLS[0]), CELL * len(CELLS)
    picture = bytearray(width * height * 4)                      # blue, green, red, alpha; rows from the top
    for row, line in enumerate(CELLS):
        for column, (name, pose, frame) in enumerate(line):
            who = art[name]
            w, h = who["w"], who["h"]
            before = 0
            for other, frames in who["poses"].items():
                if other == pose:
                    break
                before += frames
            start = (before + frame) * w * h
            left, top = column * CELL + (CELL - w) // 2, row * CELL + CELL - h
            for i, index in enumerate(who["px"][start:start + w * h]):
                if index:
                    at = ((top + i // w) * width + left + i % w) * 4
                    colour = art["pal"][index]
                    picture[at:at + 4] = bytes((colour & 255, colour >> 8 & 255, colour >> 16 & 255, 255))
    rows = [picture[y * width * 4:(y + 1) * width * 4] for y in reversed(range(height))]   # the file starts at the bottom
    header = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, width, height, 32, 8)
    target = ROOT / "addon" / "AHSnapshot" / "Welcome.tga"
    target.write_bytes(header + b"".join(rows))
    print(f"{target.relative_to(ROOT)}: {width}x{height}, {target.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
