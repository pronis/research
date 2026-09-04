# whisperX meeting rig

`~/Documents/GitHub/whisperX/scripts/` — the owner's own two commits on top of the
upstream fork: `meeting.sh`, `analyze_meeting.py`, and two note templates.

## What it crystallized

Turning a recorded meeting into notes: transcribe, work out who spoke, cut the
transcript into pieces small enough for a local model, prompt each piece, stitch
the answers, file the result. Done by hand, that is an afternoon and a cloud bill.

`meeting.sh <audio-file>` is the whole pathway now: whisperX with diarization →
`transcripts/<name>.{json,srt,txt,tsv,vtt}` → `analyze_meeting.py` chunks the
transcript, asks a **local Ollama model** for notes per chunk against a template,
then merges them into `summary.md`. `--copy-to` files the summary where notes
live; `--speakers "SPEAKER_01=Alice"` renames diarization labels so the notes say
a name.

Two details are the actual work, and both are invisible until they bite:

- The wrapper puts the venv's nvidia wheels on `LD_LIBRARY_PATH`. whisperX ships
  cuDNN/cuBLAS as pip packages that nothing puts on the linker path, so the CUDA
  backend otherwise fails to load them mid-run.
- **Both stages are resumable.** Transcription is skipped when the `.json` exists;
  a chunk already written under `<name>-notes/` is not re-asked. A killed run does
  not repay for work on disk — which is what makes a slow local model viable at all.

## Where AI re-enters

Only inside `analyze_meeting.py`, and only as the small local model reading one
chunk against a template. A better cloud model laid the pathway once; local AI
just runs it. Judgment sits in the templates — what a decision is (a chosen course
of action, not a question or an unagreed suggestion), when a heading is deleted
rather than left empty, never guessing what someone meant, no name not in the
transcript.

## Its self-check

Skim `transcripts/<name>.txt` after the first run: the diarization labels tell you
which speaker is who, and the notes are re-run with the mapping. Deleting a chunk
under `<name>-notes/` forces exactly that chunk to be redone after a template
change — the cheap way to test a prompt edit.
