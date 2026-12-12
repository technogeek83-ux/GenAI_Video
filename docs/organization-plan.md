# 5S review of the file and folder structure

## Sort (keep what is needed, set aside the rest)
- Delete only what regenerates: every `__pycache__`.
- Set aside, never delete: `input/petals_shots.txt` is the first version, written before the
  "same outfit in every shot" rule; `petals_shots_20261212-004118.txt` replaces it. It goes to `input/_archive/`.
- All generated pictures and videos are kept.
- `output/love_portraits_same_woman/reference_cafe.png` is an input (a face reference), not a result.

## Set in order (a place for everything)
```
AgnesAI/
  README.md  env_example.txt  start_studio.bat          things you open
  video_studio.py  batch_images.py  batch_videos.py  generate_prompts.py     things you run
  agnes/  cli/  studio/  web/                            code
  docs/                                                  plans and the structure rules
  test/            offline tests (free)      test/live/  real-API tests (use the network)
  input/
    generate_images.bat  generate_videos.bat             drag prompt files onto these
    prompts/      prompt files, one prompt per line
    briefs/       story scripts that the prompt writer turns into prompts
    references/   face reference photos (studio uploads land here)
    _archive/     old versions, kept out of the way
  output/
    <project>/    one folder per studio project (project.json, images, videos, export)
    batch/<name>/ results of the command-line tools, one folder per prompt file
    _trash/       deleted studio projects
```

## Shine (clean)
- No caches left behind; no unused imports; docstrings and README name the new paths.

## Standardize (one rule, written once)
- Every folder above is a constant in `agnes/config.py`; nothing else spells a path out.
- Naming: prompt files `<topic>.txt`; results `<name>_NN_<timestamp>.<ext>`; studio folders are the project's slug.

## Sustain (keep it tidy by itself)
- `test/test_layout.py` fails if a new top-level folder or a stray file appears, if the README
  forgets a folder, or if a code path points at a folder that does not exist.

## Vetting
1. **Live work.** A video for Petals shot 3 may be running and writes into `output/petals/`.
   That folder is not touched, and the studio is restarted only when it has no job waiting in the
   queue. Moving batch folders only changes what the Library shows.
2. **References and links.** The Petals project has no reference photo; no code names
   `reference_cafe.png`. Moved into `input/references/`, the studio's reference picker now offers it.
   The tools accept any path, and the drag-and-drop `.bat` files get absolute paths, so they still work.
3. **Code touched.** `agnes/config.py` (paths), `cli/*` (output folder, docs), `cli/prompts.py`
   (reads `input/briefs`, writes `input/prompts`), `studio/store.py` Library (a result under
   `batch/<name>` is listed under `<name>`, not under "batch"), the two live tests (path depth),
   README. A studio project named "batch" is safe: `create()` picks `batch-2` when a folder exists.
4. **Reversible, nothing lost.** Files are moved, not copied or deleted. The file count and
   total size of `input/` and `output/` are compared before and after, and every move is logged
   in `docs/organization-log.md` (old path, new path) so it can be undone.
5. **Verification.** Offline tests, new layout test, command-line `--dry-run`, and the Library in
   the browser must show the batch results under their old names.
