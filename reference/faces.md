# Face sets: making the picture react to the number

The renderer takes a directory instead of a single file and picks a picture per
band of the scale. This page is about where those pictures come from.

```
faces/  face-100.png  face-80.png  face-60.png  face-40.png  face-20.png
```

The number in the name is the value the picture stands for; the picture covers
everything down to the next number present in the set. Any count of files
works. The band table is read off the directory, nothing is hard-coded.

## The limit you need to know first

**A text-to-image model cannot restyle your photograph.** It draws from a
description. It does not take your face as input. So the generated route gives
you *a character* - a convincing, consistent, invented one - and not *you in a
new style*.

Turning a real photo into a painted portrait is image-to-image or instruction
editing work. That is a different class of model, and this repository ships
none. If somebody promises you "we will just stylise your avatar" with a
text-to-image generator, they have not tried it.

So there are exactly two honest routes to a face set:

1. **Pictures you already have.** Five selfies pulled from a year of photos,
   five drawings, five frames of a character somebody drew for you. Rename and
   you are done. This is the only route that keeps *your* face.
2. **Generate a character.** Everything below.

## What holds a set together

Five images have to read as one person in five states. That happens when you
freeze almost everything and move almost nothing.

| Freeze | Move |
|---|---|
| the seed - the same integer for every image | the expression: eyes, mouth, brow |
| the style sentence, word for word | the colour temperature: warm to cold |
| the identity sentence, word for word | the saturation: full colour to drained |
| framing and camera direction | |

Both the style and the identity sentences must be **byte-identical** across the
set. Retyping them "roughly the same" is how a set turns into five brothers.

The prompt has three blocks, and the order is not decoration:

```
<STYLE>.  <IDENTITY>.  <STATE>.  No text, no watermark.
```

## Three failures that shaped this shape

**1. The style must lead.** First attempt kept the descriptive order a person
would use - subject first, style at the end of the sentence:

```
Head-and-shoulders portrait of the same man: long wavy auburn hair ...,
black hoodie, three-quarter view ... Painted in thick oil brush strokes with
bold visible palette-knife marks.
```

The result was a **photograph**. Clean, well-framed, entirely unpainted: the
style clause sat behind fifty words of subject and lost. Moving the same words
to the front of the prompt turned the same seed into an actual oil painting,
canvas texture and all. Nothing else changed.

**2. The state clause must fit inside 77 tokens.** Flux conditions on two text
encoders, and the CLIP one hard-truncates at 77 tokens. The generator says so
out loud:

```
The following part of your input was truncated because CLIP can only handle
sequences up to 77 tokens: ['faint confident smile , warm golden and teal
background , warm healthy skin with bright highlights . ...']
```

That truncated tail *was* the whole state. The set came back as one person in
one mood with three different background colours - identity perfect, emotion
absent. The fix is arithmetic, not art: shorten the style and identity blocks
until the state clause fits inside the window. Roughly 30 tokens of style plus
identity, 25 of state, a short tail. Watch stderr - if your state text shows up
in that truncation warning, it is not being seen.

**3. Posture words move the whole composition.** `head tilted down` did not
tilt the head a little; it dropped the chin until the face was foreshortened
and the forehead disappeared - unusable inside a circular avatar crop. Keep the
state clause about the **face**: eyes, mouth, skin, shadows, colour. Leave
posture alone unless you want a new composition.

One posture effect turned out to be worth keeping: at the lowest state the
model pulls the hoodie's hood up on its own. Nobody asked for it, it reads as
"withdrawn" at a glance, and it survives being shrunk to 88 px. Look for
accidents like that before you fight them.

## The recipe, verified

This is the exact set in `assets/faces-example/`. Generated locally with
Flux.1-dev, 768x768, 20 steps, guidance 3.5, **seed 7 for every image**.

**Style block** (identical in all five):

```
Oil portrait painting, thick impasto brush strokes, palette-knife texture.
```

**Identity block** (identical in all five):

```
The same man: long auburn hair, red beard, black hoodie, head and shoulders,
facing the viewer.
```

**State blocks**, one per band:

| File | State block |
|---|---|
| `face-100.png` | `Face fresh and glowing, eyes wide open and bright, warm smile, chin lifted, warm golden background.` |
| `face-80.png` | `Face calm and even, eyes open and steady, faint closed-mouth smile, soft teal background.` |
| `face-60.png` | `Face tired, eyes narrowed and heavy, mouth a flat line, faint shadows under the eyes, muted grey-teal background.` |
| `face-40.png` | `Face drawn and pale, eyes half closed and heavy, dark shadows under the eyes, mouth turned down, dim grey background.` |
| `face-20.png` | `Face gaunt and ashen, eyes barely open with deep black hollows beneath, mouth slack, head drooping, cold grey background, colour drained out.` |

**Tail** (identical in all five): `No text, no watermark.`

Note how the background colour marches with the state - gold, teal, grey-teal,
grey, cold grey. That is not decoration, it is most of the readability.

The finished set was rendered through the indicator at the real Telegram sizes
and looked at. At 176 px the expression is legible. **At 88 px it is gone** -
eyes, mouth and shadows all collapse into a few pixels, and the only thing that
still reads across the five is that the picture went from gold to grey. Put the
state in the colour. The face is what somebody sees when they open the profile.

## Other styles, tested the same way

Swap only the style block; identity, state and tail stay as above. Every row
below was generated at the healthy and the drained state and looked at.

| Style | Style block | What actually came back |
|---|---|---|
| painterly | `Oil portrait painting, thick impasto brush strokes, palette-knife texture.` | the shipped set. Real canvas and knife marks in the background and the hair; the skin itself stays fairly smooth - the model resists heavy brushwork on faces |
| pixel art | `Pixel art portrait, retro 16-bit game sprite, large square pixels, hard edges, limited flat palette.` | works at both ends. Chunky visible pixels, small palette, identity survives. The most legible at 88 px of the four, because it is already built out of big blocks |
| flat vector | `Flat vector illustration, clean geometric shapes, bold solid colours, thick outlines, no gradients, no texture.` | clean and bold at the healthy state; **drifts at the drained state** - `shadows`, `hollows`, `gaunt` pull shading back in and the flat look breaks. See the fix below |
| Y2K chrome | `Y2K chrome poster art, liquid metal and iridescent holographic gradient, acid colours, lens flare and sparkle.` | **did not give a chrome poster.** It gave a photograph of the man under neon, with holographic bokeh behind him. The palette and the light arrived; the medium did not |

**The rule underneath those two failures: name a medium, not a genre.** `oil
painting`, `pixel art`, `vector illustration` are things a picture can be made
of, and the model obeys them. `poster art`, `Y2K`, `vapourwave`, `editorial`
are vibes - the model keeps them as lighting and colour and renders a
photograph underneath.

Both of the broken rows above were re-run with that rule applied, and both came
back fixed.

**Y2K as an actual illustration.** Put the medium first and let the vibe
follow:

```
Flat vector illustration, thick outlines, no gradients. Y2K chrome and
iridescent holographic palette, acid colours.
```

Same seed, same identity, same states. This time it returned a drawn portrait
on an iridescent holographic field - illustration, not photograph - and the
acid palette survived intact. Adding `glitch scanlines and split colour
channels` to the low state puts real chromatic fringing on the outlines while
the flat medium holds. So: sparkle for the fresh face, interference for the
dying one, and the medium named first in both.

**Flat vector, fixing the drained state.** In a flat style the drained state
cannot be carried by shadow words, because shadow is exactly what a flat style
does not have - asking for `hollows` and `gaunt` is asking for the shading the
style forbids, and shading is what you get. Move the state onto what flatness
can express and drop the shadow words entirely:

```
Grey skin, half closed eyes, mouth turned down, grey background, no highlights.
```

Re-run, this came back properly flat: plain shapes, grey face, no modelling.
One cost worth knowing - the beard lost its red, because `grey skin` and `no
highlights` drain the neighbouring colours too. If the hair colour is part of
the identity, name it again inside the state clause.

It is the same lesson as the 88 px measurement, one level down: colour carries
the state, modelling does not.

## Working procedure

1. Write the style and identity blocks. Generate **the worst state first**. It
   is the one that fails: healthy faces are the model's default and always come
   out. If the drained face comes out drained, the rest will follow.
2. Check stderr for the CLIP truncation warning. If your state text is in it,
   cut words until it is not.
3. Generate the remaining bands with the same seed and the same two blocks.
4. Put the finished set side by side, once at full size and once shrunk to
   88 px. At full size, is it one person? At 88 px, can you still tell the
   states apart? If the expression vanishes there, that is expected - the
   colour is meant to carry it. If nothing at all moves at 88 px, the set is
   not doing its job.
5. Name them `face-100.png` down to `face-20.png` and point `--avatar` at the
   directory.

Number of bands is your choice. Three is enough for "fine / tired / done" and
costs 40% less to generate. Ten is possible and pointless: the number on the
plate already carries the precision.

## Cost, measured

On an M4 Pro (64 GB, MPS), Flux.1-dev GGUF, 768x768, 20 steps:

| | |
|---|---|
| pipeline load, once per process | 55-81 s |
| one image | 183-193 s |
| a five-face set | about 16 minutes |

Load the pipeline once and loop inside that process. Five separate CLI calls
pay that minute of loading five times over.

Bigger is not better here. 768 px is above the renderer's 256 px floor and gets
resized to a multiple of 64 anyway, and doubling the side roughly quadruples
the time.

## Back to the renderer

```bash
python3 scripts/render.py --avatar assets/faces-example/ --value 63
# face set: 5 bands in assets/faces-example, value 63 -> face-80.png
```

The band is picked from the same value that is drawn on the plate, so the
picture can never contradict the number next to it. Rebuild the sheet in
`assets/faces.png` with `python3 scripts/make_assets.py`.
