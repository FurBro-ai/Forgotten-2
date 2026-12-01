#!/usr/bin/env python3
"""Solve nekto.me's 3-chat reCAPTCHA gate with real clicks and the shipped ONNX models.

Background
----------
nekto.me blocks matching behind a reCAPTCHA v2 gate:

    "В целях защиты от спама первые 3 чата необходимо решить каптчу.
     Чатов проведено: 0/3."

The site only proceeds once `searchPrepare(token)` carries a genuine token
(`chunk-e0dce022`, `chunk-1a5fd3dc` -> `captchaSolution` -> `onVerify`).

The repo's `extension/` solver gets that token by *forging* input: its
`eventhook/loader.js` proxies the `isTrusted` getter of every event it injects
into Google's frame. reCAPTCHA scores exactly that as automation, its verify
submissions fail, and nekto.me answers with an IP ban (measured 3/3 runs with
the extension, 0/6 without). It is also English-only, while this site serves
Russian challenges ("Выберите все изображения, где есть велосипеды"), so it
cannot solve this site anyway.

This script keeps the useful part -- the two ONNX models the extension ships
(`models/type.onnx`, `models/grid.onnx`) -- and throws away the forgery:

  * the checkbox is clicked with Playwright (a genuinely trusted event)
  * tiles are screenshotted straight out of the challenge frame
  * Russian instructions are mapped onto the models' English class names
  * tiles are clicked, and the verify button is clicked, through Playwright

Success is observed the same way the site sees it: `#recaptcha-anchor` becomes
`aria-checked="true"`, vue-recaptcha fires `verify`, and `.hcapsect` (the
"Чатов проведено: N/3" gate) disappears.

Exit codes: 0 = gate cleared, 5 = captcha not solved, 4 = probe failure.
"""
import argparse
import asyncio
import io
import json
import re
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent
MODELS = ROOT / "extension" / "models"
SITE = "https://nekto.me/audiochat/"

# Same thresholds the shipped extension uses (extension/captcha/recaptcha_ai.js).
TYPE_THRESHOLD = {
    "default": 0.50, "hydrants": 0.144, "bridges": 0.629, "boats": 0.13,
    "cars": 0.205, "crosswalks": 0.61, "taxi": 0.386, "bicycles": 0.423,
    "trafficlights": 0.331, "motorcycles": 0.273, "stairs": 0.168,
    "mountains": 0.25, "tractors": 0.39, "buses": 0.535, "palm": 0.446,
    "parkingmeter": 0.126, "chimney": 0.222,
}

# type.onnx output order (extension/captcha/recaptcha_ai.js TYPE_INDEX).
TYPE_INDEX = {
    "boats": 0, "motorcycles": 1, "palm": 2, "parkingmeter": 3, "stairs": 4,
    "taxi": 5, "tractors": 6, "bicycles": 7, "cars": 8, "hydrants": 9,
    "crosswalks": 10, "buses": 11, "trafficlights": 12, "bridges": 13,
    "chimney": 14, "mountains": 15,
}

# Russian instructions -> the models' English class names.
RUSSIAN_LABELS = {
    "велосипед": "bicycles", "велосипеды": "bicycles",
    "автобус": "buses", "автобусы": "buses", "автобусик": "buses",
    "машин": "cars", "машины": "cars", "автомобил": "cars", "автомобили": "cars",
    "такси": "taxi",
    "гидрант": "hydrants", "гидранты": "hydrants", "пожарн": "hydrants",
    "переход": "crosswalks", "переходы": "crosswalks", "пешеходн": "crosswalks",
    "светофор": "trafficlights", "светофоры": "trafficlights",
    "мотоцикл": "motorcycles", "мотоциклы": "motorcycles",
    "лестниц": "stairs", "лестницы": "stairs", "ступен": "stairs",
    "горы": "mountains", "горн": "mountains", "гор ": "mountains",
    "трактор": "tractors", "тракторы": "tractors",
    "пальм": "palm", "пальмы": "palm",
    "паркомат": "parkingmeter", "парковочн": "parkingmeter",
    "труб": "chimney", "дымоход": "chimney", "трубы": "chimney",
    "мост": "bridges", "мосты": "bridges",
    "лодк": "boats", "лодки": "boats", "катер": "boats", "каитер": "boats",
}

ENGLISH_WORDS = set(TYPE_INDEX)

START_JS = r"""
() => {
  const visible = e => !!e && !!e.getClientRects().length &&
    getComputedStyle(e).visibility !== 'hidden' &&
    (!e.checkVisibility || e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }));
  const enabled = e => visible(e) && !e.disabled && e.getAttribute('aria-disabled') !== 'true';
  const rx = /^(Начать (?:разговор|новый разговор|поиск(?:\s+собеседника)?)|Новый разговор|Следующий собеседник|Продолжить поиск)$/i;
  let btn = Array.from(document.querySelectorAll('button, a, [role=button]'))
      .find(e => enabled(e) && rx.test((e.innerText || '').trim()));
  if (!btn) btn = Array.from(document.querySelectorAll('#searchCompanyBtn, .callScreen__findBtn')).find(enabled);
  if (!btn) return null;
  btn.click();
  return (btn.innerText || '').trim().slice(0, 60);
}
"""

PAGE_STATE_JS = r"""
() => {
  const visible = e => !!e && !!e.getClientRects().length &&
    getComputedStyle(e).visibility !== 'hidden' &&
    (!e.checkVisibility || e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }));
  const body = (document.body && document.body.innerText) || '';
  const gate = Array.from(document.querySelectorAll('.hcapsect')).some(visible);
  return {
    hash: location.hash,
    gate: gate,
    counter: (body.match(/Чатов проведено:\s*\d+\s*\/\s*\d+/) || [null])[0],
    ban: Array.from(document.querySelectorAll('.banPopup')).some(visible) ||
      /(^|\n)\s*(БАН|ОГРАНИЧЕНИЕ)\s*($|\n)/im.test(body),
    ban_text: (() => {
      const el = Array.from(document.querySelectorAll('.banPopup')).find(visible);
      return el ? (el.innerText || '').replace(/\s+/g, ' ').slice(0, 300) : null;
    })(),
    connected: !!Array.from(document.querySelectorAll('.callScreen:not(.callFinished)')).some(visible),
    scanning: !!Array.from(document.querySelectorAll('.chat-step.scan')).some(visible),
    start: !!Array.from(document.querySelectorAll('#searchCompanyBtn, .callScreen__findBtn')).find(visible),
    body_head: body.replace(/\s+/g, ' ').slice(0, 200),
  };
}
"""

CHALLENGE_JS = r"""
() => {
  const ins = document.querySelector('.rc-imageselect-instructions');
  const cells = Array.from(document.querySelectorAll('table tr td'));
  const header = document.querySelector('.rc-doscaptcha-header, .rc-imageselect-error');
  return {
    present: !!ins && cells.length > 0,
    instruction: ins ? ins.innerText : null,
    cells: cells.length,
    incorrect: !!document.querySelector('.rc-imageselect-incorrect'),
    verify: (document.querySelector('#recaptcha-verify-button') || {}).textContent || null,
    header: header ? header.innerText : null,
    dynamic: ins ? /закончатся|none left|откроются|will be replaced/i.test(ins.innerText) : false,
  };
}
"""


async def safe_eval(page, expression, arg=None, default=None):
    try:
        return await page.evaluate(expression, arg)
    except Exception as error:
        return default if default is not None else {"error": str(error)[:200]}


def label_from_instruction(text):
    """Map a challenge instruction (Russian or English) onto a model class name."""
    flat = re.sub(r"\s+", " ", (text or "")).strip().lower()
    flat = flat.replace("ё", "е")
    # Prefer an explicit English class word.
    for word in re.findall(r"[a-z_]+", flat):
        if word in ENGLISH_WORDS:
            return word
        if word.rstrip("s") + "s" in ENGLISH_WORDS:
            return word.rstrip("s") + "s"
    # Otherwise match Russian stems, longest first so "велосипеды" beats "велосипед".
    for stem in sorted(RUSSIAN_LABELS, key=len, reverse=True):
        if stem in flat:
            return RUSSIAN_LABELS[stem]
    return None


def to_tensor(image: Image.Image, size: int) -> np.ndarray:
    image = image.convert("RGB").resize((size, size), Image.BILINEAR)
    data = np.asarray(image).astype(np.float32) / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    data = (data - mean) / std
    return data.transpose(2, 0, 1)[None]  # 1,3,H,W


class Solver:
    def __init__(self, log):
        self.log = log
        self.type_sess = ort.InferenceSession(str(MODELS / "type.onnx"),
                                              providers=["CPUExecutionProvider"])
        self.grid_sess = ort.InferenceSession(str(MODELS / "grid.onnx"),
                                              providers=["CPUExecutionProvider"])
        meta = json.loads((MODELS / "grid.meta.json").read_text(encoding="utf-8"))
        self.grid_meta = meta
        self.grid_index = meta.get("type_to_index", {})
        self.grid_thresholds = meta.get("thresholds_by_type", {})
        self.grid_size = int(meta.get("image_size", 450))
        self.log(f"models ready: type classes={len(TYPE_INDEX)}, "
                 f"grid classes={len(self.grid_index)}, grid_size={self.grid_size}")

    def predict_type(self, tiles, label):
        """9 (or N) 100x100 tiles through type.onnx -> per-tile booleans."""
        idx = TYPE_INDEX[label]
        thr = TYPE_THRESHOLD.get(label, TYPE_THRESHOLD["default"])
        batch = np.concatenate([to_tensor(t, 100) for t in tiles], axis=0)
        logits = self.type_sess.run(None, {"input": batch})[0][0]
        probs = 1.0 / (1.0 + np.exp(-logits))
        values = [float(p) for p in probs]
        return [bool(values[idx] > thr) for _ in tiles], values[idx], thr

    def predict_grid(self, table_image, label):
        """One 4x4 base image through grid.onnx -> 16 booleans."""
        class_idx = self.grid_index.get(label)
        if class_idx is None:
            return None, None, None
        thr = self.grid_thresholds.get(label)
        if not isinstance(thr, list) or len(thr) != 16:
            return None, None, None
        batch = to_tensor(table_image, self.grid_size)
        out = self.grid_sess.run(None, {"input": batch})[0][0]  # (11, 16)
        logits = out[class_idx]
        probs = 1.0 / (1.0 + np.exp(-logits))
        values = [float(p) for p in probs]
        return [bool(probs[i] > thr[i]) for i in range(16)], values, thr


async def read_anchor(page):
    for frame in page.frames:
        if "recaptcha" not in (frame.url or "") or "/bframe" in (frame.url or ""):
            continue
        try:
            return await frame.evaluate(
                "() => { const a = document.querySelector('#recaptcha-anchor');"
                " return a ? a.getAttribute('aria-checked') : null; }")
        except Exception:
            continue
    return None


async def read_challenge(page):
    for frame in page.frames:
        if "/bframe" not in (frame.url or ""):
            continue
        try:
            return await safe_eval(page.__class__ and frame, CHALLENGE_JS, default=None) \
                if False else await frame.evaluate(CHALLENGE_JS)
        except Exception as error:
            return {"present": False, "error": str(error)[:160]}
    return None


async def run(args):
    proxy = None
    if args.proxy:
        host, _, port = args.proxy.partition(":")
        proxy = (host, int(port or 4000))

    timeline = []

    def note(step, **fields):
        entry = dict(step=step, **fields)
        timeline.append(entry)
        print(json.dumps(entry, ensure_ascii=False, default=str), flush=True)

    solver = Solver(note)

    async with async_playwright() as pw:
        launch = dict(headless=not args.headed, channel="chromium", args=[
            "--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu",
            "--disable-quic", "--no-first-run", "--no-default-browser-check",
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
            "--autoplay-policy=no-user-gesture-required",
        ])
        if proxy:
            launch["args"] += ["--proxy-server=socks5://%s:%d" % proxy,
                               "--proxy-bypass-list=localhost;127.0.0.1;[::1]"]
        browser = await pw.chromium.launch(**launch)
        context = await browser.new_context(locale="ru-RU", timezone_id="Europe/Moscow",
                                            viewport={"width": 1280, "height": 900})
        try:
            await context.grant_permissions(["microphone"], origin="https://nekto.me")
        except Exception:
            pass
        page = await context.new_page()

        try:
            await page.goto(SITE, wait_until="domcontentloaded", timeout=45000)
        except Exception as error:
            note("goto-failed", error=str(error))
            await browser.close()
            return 4

        loop = asyncio.get_event_loop()
        deadline = loop.time() + 30
        state = {}
        while loop.time() < deadline:
            state = await safe_eval(page, PAGE_STATE_JS)
            if state.get("start"):
                break
            await asyncio.sleep(1.0)
        note("loaded", state=state)

        clicked = await safe_eval(page, START_JS, default=None)
        note("search-pressed", button=clicked)

        deadline = loop.time() + args.wait
        while loop.time() < deadline:
            state = await safe_eval(page, PAGE_STATE_JS)
            if state.get("gate") or state.get("ban") or state.get("connected"):
                break
            await asyncio.sleep(1.0)
        note("gate-seen", state=state)

        if state.get("ban"):
            note("stopped", reason="banned before solving")
            await browser.close()
            Path(args.out).write_text(json.dumps({"timeline": timeline, "final": state},
                                                 ensure_ascii=False, indent=2), encoding="utf-8")
            return 4

        # One ordinary trusted click on the checkbox.
        try:
            anchor = page.frame_locator('iframe[title="reCAPTCHA"]').locator('#recaptcha-anchor')
            await anchor.click(timeout=8000)
            note("anchor-click", result="clicked")
        except Exception as error:
            note("anchor-click", result="failed: %s" % str(error)[:180])

        solved = False
        for round_no in range(1, args.rounds + 1):
            # Wait for the challenge (or for the checkbox to pass outright).
            challenge = None
            deadline = loop.time() + 25
            while loop.time() < deadline:
                checked = await read_anchor(page)
                if checked == "true":
                    solved = True
                    break
                challenge = await read_challenge(page)
                if challenge and challenge.get("present"):
                    break
                await asyncio.sleep(1.0)
            if solved:
                note("round", n=round_no, outcome="anchor-checked")
                break
            if not challenge or not challenge.get("present"):
                note("round", n=round_no, outcome="no-challenge", challenge=challenge)
                break

            instruction = challenge.get("instruction") or ""
            label = label_from_instruction(instruction)
            note("round", n=round_no, instruction=instruction.replace("\n", " | "),
                 cells=challenge.get("cells"), label=label, dynamic=challenge.get("dynamic"))
            if not label:
                note("round", n=round_no, outcome="unsupported-label")
                break

            frame = next((f for f in page.frames if "/bframe" in (f.url or "")), None)
            if frame is None:
                note("round", n=round_no, outcome="frame-lost")
                break

            cells = frame.locator("table tr td")
            count = await cells.count()
            if count not in (9, 16):
                note("round", n=round_no, outcome="unexpected-cells", count=count)
                break

            selected = []
            detail = {}
            if count == 16:
                table = frame.locator("table").first
                png = await table.screenshot()
                image = Image.open(io.BytesIO(png))
                picks, probs, thr = solver.predict_grid(image, label)
                detail = {"kind": "4x4", "probs": [round(p, 3) for p in probs] if probs else None}
                if picks is None:
                    note("round", n=round_no, outcome="grid-label-unsupported", label=label)
                    break
                selected = [i for i, ok in enumerate(picks) if ok]
            else:
                tiles = []
                for i in range(count):
                    tiles.append(Image.open(io.BytesIO(await cells.nth(i).creenshot()))
                                 if False else Image.open(io.BytesIO(await cells.nth(i).screenshot())))
                picks, best, thr = solver.predict_type(tiles, label)
                detail = {"kind": "3x3", "prob": round(best, 4), "threshold": thr,
                          "picked": [i for i, ok in enumerate(picks) if ok]}
                selected = [i for i, ok in enumerate(picks) if ok]

            note("round", n=round_no, outcome="predicted", selected=selected, **detail)

            if not selected:
                # The instruction only allows "verify" when nothing is left.
                if not challenge.get("dynamic"):
                    note("round", n=round_no, outcome="nothing-selected-static")
                    # Fall back to the single most probable tile rather than
                    # submitting an empty static round (which always fails).
                    if count == 9:
                        tiles = [Image.open(io.BytesIO(await cells.nth(i).screenshot()))
                                 for i in range(count)]
                        _, best, _ = solver.predict_type(tiles, label)
                        # recompute per-tile probabilities to pick the argmax
                        idx = TYPE_INDEX[label]
                        batch = np.concatenate([to_tensor(t, 100) for t in tiles], axis=0)
                        logits = solver.type_sess.run(None, {"input": batch})[0][0]
                        probs = 1.0 / (1.0 + np.exp(-logits))
                        ranked = sorted(range(count), key=lambda i: -float(probs[i][idx]))
                        selected = ranked[:1]
                        note("round", n=round_no, outcome="fallback-argmax",
                             selected=selected, prob=float(probs[selected[0]][idx]))
                    else:
                        break
                else:
                    note("round", n=round_no, outcome="verify-empty-dynamic")

            for index in selected:
                try:
                    await cells.nth(index).click(timeout=4000)
                except Exception as error:
                    note("tile-click-failed", index=index, error=str(error)[:120])
                await asyncio.sleep(0.35 + 0.25 * ((index * 7) % 3))

            # Let replacement tiles (dynamic grids) reveal before verifying.
            if challenge.get("dynamic") and selected:
                await asyncio.sleep(1.1)

            try:
                await frame.locator("#recaptcha-verify-button").click(timeout=5000)
                note("round", n=round_no, outcome="verify-clicked")
            except Exception as error:
                note("round", n=round_no, outcome="verify-click-failed", error=str(error)[:160])
                break

            # Give Google time to evaluate the submission.
            await asyncio.sleep(3.0)

        deadline = loop.time() + 15
        while loop.time() < deadline:
            checked = await read_anchor(page)
            if checked == "true":
                solved = True
                break
            state = await safe_eval(page, PAGE_STATE_JS)
            if state.get("ban") or not state.get("gate"):
                break
            await asyncio.sleep(1.0)

        # The site's own vue-recaptcha fires `verify` -> `captchaSolution` ->
        # `searchPrepare(token)`; watch the gate actually disappear.
        gate_cleared = False
        deadline = loop.time() + args.settle
        while loop.time() < deadline:
            state = await safe_eval(page, PAGE_STATE_JS)
            if state.get("ban"):
                break
            if not state.get("gate"):
                gate_cleared = True
                break
            await asyncio.sleep(1.0)

        final = await safe_eval(page, PAGE_STATE_JS)
        final_url = page.url
        note("final", state=final, anchor=await read_anchor(page), url=final_url)
        await browser.close()

    out = {"proxy": args.proxy or "direct", "final_url": final_url, "final": final,
           "gate_cleared": gate_cleared, "solved": solved, "timeline": timeline}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str),
                              encoding="utf-8")
    print(json.dumps({"saved": args.out, "solved": solved, "gate_cleared": gate_cleared,
                      "banned": bool(final.get("ban")), "counter": final.get("counter")},
                     ensure_ascii=False))
    return 0 if gate_cleared else 5


def main():
    ap = argparse.ArgumentParser(description="solve the nekto.me reCAPTCHA gate with real clicks")
    ap.add_argument("--proxy", default="", help="socks5 host:port (empty = direct)")
    ap.add_argument("--headed", action="store_true", help="run headed (needs DISPLAY / xvfb-run)")
    ap.add_argument("--wait", type=float, default=40.0, help="seconds to wait for the gate")
    ap.add_argument("--rounds", type=int, default=4, help="max challenge rounds")
    ap.add_argument("--settle", type=float, default=30.0, help="seconds to watch the gate clear")
    ap.add_argument("--out", default="/tmp/opencode/captcha_solve.json")
    args = ap.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
