"""Compare the same VAD-segmented synthetic clips with and without name hints."""
import argparse
from engine import ROOT, RATE, np, audio, load, game_hints, recognize
from live import FRAME, Detector, segment


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model", choices=["base.en", "small.en"], default="base.en")
    p.add_argument("--device", choices=["cpu", "cuda"], default="cuda")
    args = p.parse_args()
    model = load(args.model, args.device)
    hints = game_hints("1999")
    print("Hints:", hints)
    for name in ("call", "greeting", "button", "proposal", "name", "promise",
                 "house", "report", "control", "polite"):
        samples = np.pad(audio(ROOT / "samples" / f"{name}.wav"), (0, RATE))
        frames = (samples[i:i+FRAME] for i in range(0, len(samples)-FRAME+1, FRAME))
        clips = []
        segment(frames, Detector(), lambda n, final, parts: clips.append(np.concatenate(parts)), False)
        if not clips:
            raise RuntimeError(f"No speech detected in {name}")
        for clip in clips:
            print(name, "plain:", recognize(model, clip))
            print(name, "1999: ", recognize(model, clip, hints=hints), flush=True)


if __name__ == "__main__":
    main()
