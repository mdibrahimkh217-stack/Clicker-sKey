# Handover: round 24-hour animation frames

You are making a numbered set of still pictures. They will be shown one after another inside a small round window. You do not need to know which program shows them. Follow this note exactly.

## Step 1: Ask before making anything
Show this menu in the user's language and wait for the answer.

**What do you want to see?** (pick a number, or describe your own)
1. A ball moving on a field (football / cricket / volleyball)
2. A person running (man / woman / boy / girl / baby)
3. Day and night cycle (Earth or Mars), for example a sea with waves from morning to night
4. A rotating planet (Earth / Mars / Saturn)
5. A river, waterfall, rain or passing seasons
6. A rising scene (moonrise / sunrise / earthrise)
7. Deep space (Mars / Saturn / Pluto / Andromeda / Milky Way)
8. A spaceship (rocket / hyperspace ship / UFO)
9. An animal running (tiger / cat / horse / deer)
10. A sand clock (10 min / 1 h / 2 h / 24 h)
11. An analogue clock (beautiful / very simple / retro)
12. A digital clock (colourful / classic / retro)
13. A binary clock
14. A book with turning pages
15. A vehicle moving (bicycle / car / aeroplane / ship / helicopter)
16. A miner digging
17. Sea life swimming (fish / dolphin / blue whale / starfish / jellyfish / seahorse)
18. A hot air balloon flying

*Stories that unfold through the whole day (these look best):*

19. A person's daily life (wakes, works, eats, reads, sleeps at the matching hour)
20. A tree or flower living one day (opens in the morning, closes at night)
21. A village or city window (lights come on in the evening, traffic changes)
22. A lighthouse by the sea (beam at night, boats by day)
23. A candle or a water tank showing how much of the day is left
24. A long train journey through changing landscapes
25. A petri dish where bacterial colonies grow over 24 hours
26. An egg that slowly cracks and hatches a chick

*More moving scenes:*

27. A wheel that keeps rotating (cart / bicycle / gear / water wheel / Ferris wheel)
28. A flowing river (mountain / village / forest)
29. A dancing ball (bouncing, squashing, changing colour)
30. A singing bird (beak opening, music notes, head moving)

Then ask only the questions that matter for that choice, each with options:
- **Which one?** (the variety listed above)
- **Style:** realistic / cartoon / flat and simple / pixel art / watercolour
- **Colours:** natural / bright / dark / your own (for a sand clock, ask the sand colour)
- **Clock format:** 12-hour AM/PM or 24-hour
- **Smoothness:** light (24 or 96 pictures) / medium (288) / fine (1440) / very fine (8640) / every second (86400)

**If the user wants it smoother (1440 pictures or more), you must also ask:** "What picture quality do you want?"

| Choice | What it is | Picture size | File size |
|---|---|---|---|
| ASCII | art made of text characters, saved as an image | 400 × 400 | very small |
| Pixel art | blocky retro look | 400 × 400 | very small |
| Standard (recommended) | normal quality | 400 × 400 | moderate |
| HD | sharper source | 1080 × 1080 | large |
| 4K | sharpest source | 2160 × 2160 | huge |

Tell the user: the round window shows pictures at only about 400 × 400, so HD and 4K will look almost the same there. They are useful only if the pictures will also be used elsewhere. If they still choose HD or 4K, make it, after telling them the total size.

## Step 2: Understand the timing
All pictures together always fill exactly **24 hours**, in equal shares. Then they start again.

| Pictures | Each one stays |
|---|---|
| 24 | 1 hour |
| 96 | 15 minutes |
| 288 | 5 minutes |
| 1440 | 1 minute |
| 8640 | 10 seconds |
| 86400 | 1 second |

Tell the user this before you start: it moves in steps, like a clock hand, not like a video.

- **Day-long stories** (sea, sky, seasons): picture 1 is midnight. Change light and colour gradually: night, dawn, morning, noon, afternoon, sunset, night.
- **Repeating motion** (running, ball, planet, spaceship): draw one smooth cycle, then copy it again and again until the set is full. The last picture of a cycle must lead naturally into the first.
- **Short timers** (10 min, 1 h): draw one full run, then repeat it (1 h = 24 runs, 10 min = 144 runs).
- **Binary clock:** show hours and minutes as rows or columns of lit and unlit dots. Ask: pure binary or one column per digit (BCD)? Ask whether to show small labels. Make it with code so every dot is correct.
- **Book:** ask whether pages show only lines and pictures, or text. A page turn is a repeating cycle.
- **Clocks:** use 1440 pictures, one per minute. Picture 1 is 00:00.

### Very large sets (86400 pictures)
This is allowed when the user chooses it. Do not refuse or silently reduce the number.
- First tell the user the likely total size (measure your samples and multiply) and that making, unzipping and loading will take a long time.
- Make them with code, never one at a time with an image generator. Prefer JPEG or WebP to save space.
- Make one repeating cycle, then copy it, changing only light and colour with the time of day if the scene needs that.
- Deliver in several ZIP parts if one file is too big. Numbering continues across parts (1 to 86400).

## Step 3: Shape and size (never break these)
1. Every picture is **square, 400 × 400 pixels** unless the user chose HD or 4K, and all are the same size.
2. Only a **circle** touching the four edges will be visible. The corners are cut away.
3. Keep the subject, faces, numbers and clock hands inside the **central circle, three quarters of the picture's width (300 px at 400)**.
4. The background fills the whole square. No border, frame, drop shadow, caption or watermark.
5. ASCII art must use large characters so it stays readable at 400 × 400. Use large, clear shapes with strong contrast. The window is small, so fine detail disappears.
6. The camera, horizon, subject size and art style stay the same in every picture. Change only what is meant to move.
7. Formats: PNG, JPEG or WebP.
8. Names are plain serial numbers: `1.png`, `2.png`, `3.png` … with no gaps.

## Step 4: Make them
- First make **3 sample pictures** (start, middle, end) and get the user's approval.
- Show each sample cut to a circle, if you can.
- If you can run code, draw the pictures with code. This keeps clocks exact and motion steady.
- If you can only generate images one at a time, say so, suggest 24 or 96 pictures, and keep the same description of the scene in every request. Never write clock times with an image generator unless you have checked every digit.
- If you cannot make picture files at all, say so. Do not pretend. Give one detailed prompt per picture instead.

## Step 5: Deliver one ready theme file

**The final result must be a single `.cktheme` file.** Do not deliver a folder of pictures, and do not ask the user to select pictures or set a time by hand.

If you write a Python script, use this template. Change **only** `NAME`, `FRAMES`, `START` and `draw_frame()`. Do not change the saving part.

```python
import io, json, math, zipfile
from PIL import Image, ImageDraw          # pip install pillow

NAME = "My animation"
FRAMES = 1440          # how many pictures share 24 hours
START = 0              # when picture 1 starts, in minutes after midnight (0 = 12:00 AM)
SIZE = 400


def draw_frame(i, n):
    """Return picture number i (0 ... n-1) as a SIZE x SIZE image."""
    day = i / n                                   # 0 = picture 1, 0.5 = twelve hours later
    im = Image.new("RGB", (SIZE, SIZE), (10, 20, 50))
    d = ImageDraw.Draw(im)
    x = 200 + 120 * math.cos(2 * math.pi * day)   # EXAMPLE ONLY: replace with your scene
    y = 200 + 120 * math.sin(2 * math.pi * day)
    d.ellipse([x - 30, y - 30, x + 30, y + 30], fill=(255, 210, 60))
    return im


# ---------- do not change below ----------
FILE = "".join(c if c.isalnum() else "-" for c in NAME) + ".cktheme"
schedule = []
with zipfile.ZipFile(FILE, "w") as z:
    for i in range(FRAMES):
        buf = io.BytesIO()
        draw_frame(i, FRAMES).convert("RGB").save(buf, "PNG")
        name = f"img/{i + 1}.png"
        z.writestr(name, buf.getvalue())
        schedule.append([START, name])
        if (i + 1) % 100 == 0:
            print(i + 1, "of", FRAMES)
    z.writestr("data.json", json.dumps({"name": NAME, "globe_transparency": 0,
                                        "globe_schedule": schedule}))
print("Done:", FILE)
```

If you make pictures without code, pack them into the same layout yourself: a ZIP renamed to `.cktheme`, with `img/1.png`, `img/2.png` ... and `data.json` as above (every pair uses the same `START`). If you cannot make files, give the user the script.

Tell the user: how to run it (`pip install pillow`, then `python3 make_theme.py`), how many pictures there are, and that the `.cktheme` file is opened with **Load theme**, then **Save & apply**.

Check first: the count is right, no number is missing, all sizes match, and nothing important is cut off by the circle.
