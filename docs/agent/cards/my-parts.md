# My parts and building instructions

Use this card when the user wants a model built from LEGO sets they own, or wants building instructions.

## Build from the user's own parts

The inventory lists the user's pieces as LDraw part codes, LDraw colour codes and counts. It persists between chats.

```sh
./ldraw-agent my-parts show                      # what the user owns, most plentiful first
./ldraw-agent my-parts show 'slope 2x2'          # filter by words in part number, name or colour
./ldraw-agent my-parts import 10305 31120 --copies 1   # add sets (needs REBRICKABLE_API_KEY)
./ldraw-agent my-parts add 3001 4 10             # loose pieces: part, colour code, quantity
./ldraw-agent my-parts colours any               # allow any colour of an owned part (default: exact)
./ldraw-agent my-parts off                       # build freely again; `on` restores the limit
```

While the inventory is on:

- `search parts` and `discover search parts` only return owned parts, each with an `owned` list such as `4 Red x8`. Add `--all-parts` only to learn a part's number; do not place it.
- `build` and `review` fail with `inventory.shortage` when the model uses more of a part, in a colour, than the user owns. Each error says what the user does own of that part. Swap the part, recolour it to an owned colour, or simplify, then rebuild.
- `my-parts check ai-NAME.mpd` compares any MPD with the inventory.

Plan around the inventory from the start. Run `my-parts show` before the brief, pick a subject and scale the pieces can support, and choose the palette from the colours the user has most of. Brick counts are a hard limit: a 2 x 4 brick the user owns eight of can appear at most eight times in the whole model, across every module.

If the user names sets that are not imported yet, import them first. If the key is missing, ask the user to add `REBRICKABLE_API_KEY` in Settings (free at rebrickable.com: Account, Settings, API).

## Building instructions

After the model passes `build` and `review`, make the manual from the delivered MPD:

```sh
./ldraw-agent instructions output/TASK/ai-NAME.mpd --outdir output/TASK/instructions
```

This writes `instructions.pdf` (cover, one page per step with the new pieces pictured and counted, parts list), the step renders in `steps/`, and `ai-NAME-instructions.mpd`, the same model flattened with one `STEP` per page. Publish that stepped MPD with `publish_model` too, so the step player shows the same order.

Steps go bottom-up by height; sideways (SNOT) pieces and wheels follow the pieces they attach to. Open several step images and check that every new piece rests on something already built. When an order is wrong:

- `--per-step 3` makes smaller steps;
- `--order source` keeps the model's own `STEP`s instead, for a plan whose steps already follow build order.

Link the PDF in the final reply.
