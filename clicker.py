#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
🎯 Surf-Bash CAPTCHA Clicker — v2 (graph-paper + shape matching)
================================================================
Naya CAPTCHA = 4 cells:
   cell 1..3  -> graph-paper boxes (yahin click karna hai)
   cell 4     -> CLUE cell: laal "Click" + target shape  (KABHI click nahi)

Ab do tarah ke layout chalta hai:
   A) purana  : 3 graph-paper box + clue cell (bada blue shape)
   B) naya     : 3 DOODLE box + "Click" cell jisme ek clue glyph (X, $, +, 2 ...)
                 + alag GO box  —  wahi glyph jis doodle box me hai, wo click karna hai
                 (glyph ka rang / style / dash / rotation badal sakta hai)

Kaam:
   1. clue cell se glyph nikalo (laal "Click" text blank karke)
   2. box 1..3 me sabse bada doodle nikalo (dotted/dashed glyph ke dots pehle jode
      jate hain) aur usko chamfer-distance se match karo
      (+ hole-count: @, d, $ jaise round glyph alag pehchane jayein)
   3. clear match -> wahi box  |  match na mile -> pehle 3 box me se RANDOM ek
      (screen par random jagah kabhi nahi — sirf CAPTCHA ke andar)
   4. timer ke dauraan sirf search; "GO" dikhte hi USI FRAME me click

Ye version asli Surf Bash CAPTCHA ke liye bana hai jisme:
  - boxes graph-paper (squared) hote hain
  - shapes patli colored lines (blue/green/red) se bane hote hain
  - grid lines aur dots/dashes noise hain — inhe ignore kiya jata hai
  - target shape boxes me ghumaya (rotate) hua ho sakta hai

Setup: sab auto (packages + Tesseract) — kuch download nahi karna.

CHALAO:
   clicker.bat par double-click      (ya)      python clicker.py

OPTIONS:
   --once            ek baar solve karke exit
   --dry-run         sirf batao kaunsa box, click NA karo
   --debug           debug/ folder me annotated image save karo
   --manual          region khud select karo (auto-detect fail ho to)
   --region x,y,w,h  region CMD se do
   --interval 0.4    scan gap (seconds)
   --min-match 0.4   isse kam score = "match nahi mila" -> random box
   --go-timeout 3    'Go' na mile to bhi 3s baad click (default 0 = sirf Go par)
   --clicks 2        double-click
   --no-pause        band hone par Enter na puche

STOP: Ctrl+C  ya  mouse screen corner par (emergency stop)
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import platform
import random
import re
import tempfile
import threading
import time
import traceback
import urllib.request

if os.name == 'nt':
    os.system('')  # Windows CMD me ANSI colors

CONFIG = {
    "scan_interval": 0.3,
    "click_delay": 0.02,        # click se pehle chhota gap (pehle 0.12s)
    "min_confidence": 0.22,     # isse kam = "pata nahi" (log me warning)
    "min_wait": 0.0,            # 0 = apna koi timer nahi — "GO" dikhne par click
                                # (site ka countdown slot_state() se padha jata hai)
    "min_match": 0.32,          # best score isse kam -> match kamzor (best box hi click hoga)
    "glyph_weight": 0.65,       # naya clue-glyph (chamfer) score ka weight
    "min_margin": 0.01,         # best - 2nd best isse kam -> dhundhla -> random box
    "clicks": 1,                # ek cell par kitne clicks
    "go_timeout": 0.0,          # 0 = sirf 'Go' dikhne par click (timer ke baad)
    "blind_click": True,        # CAPTCHA detect na ho to seedha click (GO ka intezaar nahi)
    "blind_after": 1.2,         # itne second tak kuch detect na ho -> blind click
    "blind_cooldown": 2.5,      # do blind clicks ke beech gap
    "max_captchas": 12,         # ek screen par max itne CAPTCHA track honge (8-10 browser)
    "blind_gap": 4.0,           # itne second tak kuch na mila ho tabhi blind click
                                # (click ke turant baad page load ho raha ho to nahi)
    "debug": False,
}

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REGION_FILE = os.path.join(SCRIPT_DIR, 'region.txt')
DEBUG_DIR = os.path.join(SCRIPT_DIR, 'debug')
LOG_FILE = os.path.join(SCRIPT_DIR, 'clicker_log.txt')
LAYOUT_CACHE = os.path.join(SCRIPT_DIR, 'layout_cache.json')

pyautogui = Image = pytesseract = cv2 = np = None


class C:
    GREEN = "\033[92m"; RED = "\033[91m"; YELLOW = "\033[93m"
    BLUE = "\033[94m"; CYAN = "\033[96m"; BOLD = "\033[1m"; RESET = "\033[0m"
    MAGENTA = "\033[95m"


def ts():
    return time.strftime('%H:%M:%S')


def _log_write(line):
    """Har line file me bhi save karo — window band ho jaye to bhi trace mile."""
    try:
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


def log(msg):
    line = f"[{ts()}] {msg}"
    print(line, flush=True)
    _log_write(line)


def crash_report(exc_type=Exception, exc=None, tb=None):
    """Crash ko log karo aur window turant band na ho."""
    if tb is None:
        tb = sys.exc_info()[2]
    if exc is None:
        exc = sys.exc_info()[1]
    text = ''.join(traceback.format_exception(exc_type, exc, tb))
    print(text, flush=True)
    _log_write('\n===== CRASH ' + ts() + ' =====\n' + text)
    try:
        print(f"\n{C.RED}Kuch galti hui — poori detail {os.path.basename(LOG_FILE)} me save ho gayi.{C.RESET}")
        input('ENTER dabao band karne ke liye...')
    except Exception:
        pass


# ==================== AUTO SETUP ====================
def ensure_deps():
    global pyautogui, Image, pytesseract, cv2, np
    pkgs = [('pyautogui', 'pyautogui'), ('PIL', 'pillow'), ('pytesseract', 'pytesseract'),
            ('cv2', 'opencv-python'), ('numpy', 'numpy')]
    missing = []
    for mod, pkg in pkgs:
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        print(f"{C.YELLOW}📦 Setup: {', '.join(missing)} install kar raha hoon...{C.RESET}")
        cmds = [[sys.executable, '-m', 'pip', 'install'] + missing]
        if os.name != 'nt':
            cmds.insert(0, [sys.executable, '-m', 'pip', 'install',
                            '--break-system-packages'] + missing)
        ok = False
        for cmd in cmds:
            try:
                subprocess.check_call(cmd)
                ok = True
                break
            except subprocess.CalledProcessError:
                continue
        if not ok:
            print(f"{C.RED}❌ Install fail. Internet check karo phir dobara chalao.{C.RESET}")
            sys.exit(1)
        print(f"{C.GREEN}✅ Packages ready!{C.RESET}")

    import pyautogui as _pg
    from PIL import Image as _Img
    import pytesseract as _pt
    import cv2 as _cv
    import numpy as _np
    pyautogui, Image, pytesseract, cv2, np = _pg, _Img, _pt, _cv, _np
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.02


def find_tesseract():
    p = shutil.which('tesseract')
    if p:
        return p
    for c in [r'C:\Program Files\Tesseract-OCR\tesseract.exe',
              r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe',
              os.path.expandvars(r'%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe'),
              '/usr/bin/tesseract', '/usr/local/bin/tesseract', '/opt/homebrew/bin/tesseract']:
        if os.path.exists(c):
            return c
    return None


def download_tesseract_windows():
    if shutil.which('winget'):
        print("   winget se Tesseract install...")
        subprocess.run(['winget', 'install', '--id', 'UB-Mannheim.TesseractOCR', '-e',
                        '--accept-source-agreements', '--accept-package-agreements'],
                       capture_output=True)
        p = find_tesseract()
        if p:
            return p
    try:
        with urllib.request.urlopen(
                'https://api.github.com/repos/UB-Mannheim/tesseract/releases/latest', timeout=30) as r:
            data = json.load(r)
        url = next((a['browser_download_url'] for a in data.get('assets', [])
                    if 'w64-setup' in a.get('name', '') and a['name'].endswith('.exe')), None)
        if not url:
            return None
        inst = os.path.join(tempfile.gettempdir(), 'tesseract-setup.exe')
        print(f"   Downloading {os.path.basename(url)} ...")
        urllib.request.urlretrieve(url, inst)
        print("   Silent install (thoda time lagega)...")
        subprocess.run([inst, '/S'], timeout=300)
        return find_tesseract()
    except Exception as e:
        print(f"   fail: {e}")
        return None


def ensure_tesseract():
    path = find_tesseract()
    if not path and os.name == 'nt':
        print(f"{C.YELLOW}🔤 Tesseract nahi mila — auto install...{C.RESET}")
        path = download_tesseract_windows()
    if not path:
        print(f"{C.RED}❌ Tesseract OCR nahi mila{C.RESET}")
        print("   Install: https://github.com/UB-Mannheim/tesseract/wiki")
        sys.exit(1)
    pytesseract.pytesseract.tesseract_cmd = path


# ==================== SCREEN + DPI ====================
def set_dpi_aware():
    """
    Windows par process ko DPI-aware banao.

    KYUN: 125%/150% display scaling par DPI-unaware process ka screenshot
    (physical px) aur click (logical px) alag hota hai — click GALAT jagah
    lagta hai. DPI-aware hone ke baad teeno (screenshot, size, click)
    physical px me hote hain -> koi conversion nahi -> click sahi jagah.
    """
    if os.name != 'nt':
        return 'n/a'
    try:
        import ctypes
    except Exception:
        return 'no-ctypes'
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # per-monitor v2
        return 'per-monitor'
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()           # system aware
        return 'system'
    except Exception:
        return 'failed'


class Screen:
    """
    Screenshot aur click — dono ka mapping ek jagah.
    DPI-aware hone ke baad scale 1.0 hona chahiye (physical px).
    Agar OS phir bhi scale de, to usi hisaab se convert karte hain.
    """

    def __init__(self):
        self.scale = 1.0
        self.dpi_mode = set_dpi_aware()
        try:
            sw, sh = pyautogui.size()
            shot = pyautogui.screenshot()
            self.phys_w, self.phys_h = shot.size
            self.logi_w, self.logi_h = sw, sh
            if sw:
                self.scale = shot.size[0] / float(sw)
        except Exception:
            self.phys_w = self.phys_h = self.logi_w = self.logi_h = 0
        self.shot_w, self.shot_h = self.phys_w, self.phys_h

        # shakki scale ko 1.0 maan lo (1.0/1.25/1.5/1.75/2.0 hi asli hote hain)
        if abs(self.scale - 1.0) <= 0.04:
            self.scale = 1.0
        else:
            for real in (1.25, 1.5, 1.75, 2.0, 1.1, 1.33):
                if abs(self.scale - real) < 0.06:
                    self.scale = real
                    break

        if self.scale != 1.0:
            log(f"{C.YELLOW}🖥️  Screen {self.phys_w}x{self.phys_h} px, DPI mode={self.dpi_mode}, "
                f"scaling {self.scale:.2f}x — clicks convert honge{C.RESET}")
        else:
            log(f"🖥️  Screen {self.phys_w}x{self.phys_h} px, DPI mode={self.dpi_mode}, scaling 1.0x")

    def grab(self):
        return pyautogui.screenshot().convert('RGB')

    def to_logical(self, px, py):
        """Screenshot px -> click coords."""
        if self.scale == 1.0:
            return float(px), float(py)
        return px / self.scale, py / self.scale


# ==================== OCR ====================
def ocr_words(img, upscale=2, psm=11):
    """OCR words -> [{text,x,y,w,h}] (img ke original coords me)."""
    w, h = img.size
    big = img.resize((w * upscale, h * upscale), Image.LANCZOS)
    cfg = f'--psm {psm}'
    try:
        data = pytesseract.image_to_data(big, config=cfg, output_type=pytesseract.Output.DICT)
    except Exception:
        return []
    out = []
    for i in range(len(data['text'])):
        t = (data['text'][i] or '').strip()
        if not t:
            continue
        out.append({'text': t.lower(),
                    'x': data['left'][i] / upscale, 'y': data['top'][i] / upscale,
                    'w': data['width'][i] / upscale, 'h': data['height'][i] / upscale})
    return out


def locate_words(img):
    """
    'Click'/'Go' dhoondhne ke liye multi-pass OCR.
    Pass 1: RGB 2x  |  Pass 2: grayscale 3x  |  Pass 3: sirf red text 3x
    (asli screen par ek hi pass kabhi fail ho jata hai)
    """
    arr = np.array(img)

    w1 = ocr_words(img, upscale=2, psm=11)
    if find_word(w1, 'click'):
        return w1

    found = list(w1)

    try:
        g = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        w2 = ocr_words(Image.fromarray(g).convert('RGB'), upscale=3, psm=11)
        found += w2
        if find_word(found, 'click'):
            return found
    except Exception:
        pass

    try:
        a = arr.astype(np.int16)
        red = ((a[:, :, 0] - a[:, :, 1] > 50) & (a[:, :, 0] - a[:, :, 2] > 50)).astype(np.uint8)
        red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((2, 2), np.uint8))
        redimg = 255 - cv2.dilate(red * 255, np.ones((2, 2), np.uint8))  # black text on white
        w3 = ocr_words(Image.fromarray(redimg).convert('RGB'), upscale=3, psm=11)
        found += w3
    except Exception:
        pass

    return found


def _clean(text):
    return text.strip().strip('.,:;!|()[]{}\'"`~-').lower()


def find_word(words, kw, min_conf_h=6):
    """Substring match (jaise 'click' -> 'Click')."""
    for w in words:
        txt = _clean(w['text'])
        if kw in txt and w['h'] >= min_conf_h:
            return w
    return None


def find_word_exact(words, kw, min_conf_h=8, max_len=3):
    """Exact match — 'go' ko 'Google'/'Logo' se match hone se bachata hai."""
    for w in words:
        txt = _clean(w['text'])
        if txt == kw and w['h'] >= min_conf_h:
            return w
        if txt.startswith(kw) and len(txt) <= max_len and w['h'] >= min_conf_h:
            return w
    return None


# ==================== LAYOUT DETECTION ====================
def _group_line_positions(flags, min_gap=4):
    idx = np.where(flags)[0]
    if len(idx) == 0:
        return []
    groups, cur = [], [idx[0]]
    for v in idx[1:]:
        if v - cur[-1] <= min_gap:
            cur.append(v)
        else:
            groups.append(int(np.mean(cur)))
            cur = [v]
    groups.append(int(np.mean(cur)))
    return groups


STRIP_FAIL = ''   # aakhri fail ka reason (log me dikhta hai)


def _thin_hlines(mask_rows, wy0, min_frac=0.5, max_thick=4):
    """Row-profile se patli lines nikalo (moti dark bars ignore)."""
    out, i = [], 0
    while i < len(mask_rows):
        if mask_rows[i] > min_frac:
            j = i
            while j < len(mask_rows) and mask_rows[j] > min_frac:
                j += 1
            if 1 <= (j - i) <= max_thick:
                out.append(int(round(wy0 + (i + j - 1) / 2.0)))
            i = j
        else:
            i += 1
    return out


def _edge_separators(gray, top, bottom, min_gap):
    """
    Vertical edges (Sobel) se cell boundaries — jab lines itni halki hon ki
    dark-threshold se na mile (blur / zoom / antialias).
    Graph paper ki halki grid lines strong edge nahi deti, isliye unhone
    cell borders hi bachte hain.
    """
    band = gray[top + 2:bottom - 1, :]
    if band.size == 0:
        return []
    fb = band.astype(np.float32)
    gx = np.abs(cv2.Sobel(fb, cv2.CV_32F, 1, 0, ksize=3))
    # har column me kitne rows par strong edge hai
    cover = (gx > 90).mean(axis=0)
    if cover.max() <= 0:
        return []
    need = max(0.35, 0.7 * cover.max())
    cand = [x for x in range(len(cover)) if cover[x] >= need]
    groups = []
    for x in cand:
        if groups and x - groups[-1][-1] <= 3:
            groups[-1].append(x)
        else:
            groups.append([x])
    out = []
    for g in groups:
        pos = int(np.mean(g))
        if not out or pos - out[-1] >= max(6, min_gap // 2):
            out.append(pos)
    return out


def _strip_with_threshold(gray, click_w, thr):
    """Ek threshold se strip dhoondhne ki koshish. Return (cells, strip)."""
    H, W = gray.shape
    th = max(9, int(click_w['h']))
    cx = int(click_w['x'] + click_w['w'] / 2)
    cy = int(click_w['y'] + click_w['h'] / 2)

    # 1) Horizontal borders (patli lines hi)
    wx0 = max(0, cx - int(10 * th)); wx1 = min(W, cx + int(6 * th))
    wy0 = max(0, cy - int(8 * th)); wy1 = min(H, cy + int(8 * th))
    sub = gray[wy0:wy1, wx0:wx1]
    if sub.size == 0:
        return [], None
    rows = (sub < thr).mean(axis=1)

    top = bottom = None
    for need in (0.5, 0.4, 0.3):
        thin = _thin_hlines(rows, wy0, need)
        above = [y for y in thin if y < cy]
        below = [y for y in thin if y > cy]
        if above and below:
            top = max(above)
            cands = [y for y in below if y > top + 2.0 * th]
            bottom = min(cands) if cands else max(below)
            break
    if top is None or bottom is None:
        return [], None
    if bottom - top < 2.2 * th:
        # text ke andar ki lines mili — band bahut chhota hai, skip
        return [], None

    # 2) Vertical dividers (band ke andar, poori chaudai par)
    band = gray[top + 2:bottom - 1, :]
    if band.size == 0:
        return [], None
    cols = (band < thr).mean(axis=0)
    dividers = []
    for need in (0.75, 0.6, 0.5, 0.4, 0.3):
        dividers = _group_line_positions(cols > need)
        if len(dividers) >= 2:
            break
    if len(dividers) < 2:
        # halki lines / blur -> vertical edges se
        dividers = _edge_separators(gray, top, bottom, th)
    if len(dividers) < 2:
        return [], None

    # 3) Click wale cell se chain
    pair = None
    for i in range(len(dividers) - 1):
        if dividers[i] <= cx <= dividers[i + 1]:
            pair = i
            break
    if pair is None:
        return [], None
    cell_w = dividers[pair + 1] - dividers[pair]
    if cell_w < 0.6 * th:
        return [], None

    lo, hi = pair, pair + 1
    # CAPTCHA ki cells lagbhag barabar hoti hain — bahar ki cheezein (ads)
    # is ratio ke bahar nikal jati hain, isliye chain wahin ruk jati hai
    while lo - 1 >= 0 and 0.72 * cell_w <= dividers[lo] - dividers[lo - 1] <= 1.35 * cell_w:
        lo -= 1
    while hi + 1 < len(dividers) and 0.72 * cell_w <= dividers[hi + 1] - dividers[hi] <= 1.35 * cell_w:
        hi += 1

    cells = [(dividers[k] + 2, top + 3, dividers[k + 1] - 2, bottom - 2)
             for k in range(lo, hi)]
    strip = (dividers[lo], top, dividers[hi], bottom)
    return cells, strip


def _fallback_cells(gray, click_w, thr):
    """
    Last resort: dividers na mile to graph-paper cell width (1.4 x height)
    maan kar cells banao — Click cell se left ki taraf.
    """
    H, W = gray.shape
    th = max(9, int(click_w['h']))
    cx = int(click_w['x'] + click_w['w'] / 2)
    cy = int(click_w['y'] + click_w['h'] / 2)

    # horizontal band (dono thresholds try)
    for t in (thr, 150, 170):
        wx0 = max(0, cx - int(10 * th)); wx1 = min(W, cx + int(6 * th))
        wy0 = max(0, cy - int(8 * th)); wy1 = min(H, cy + int(8 * th))
        sub = gray[wy0:wy1, wx0:wx1]
        if sub.size == 0:
            continue
        rows = (sub < t).mean(axis=1)
        thin = _thin_hlines(rows, wy0, 0.4)
        above = [y for y in thin if y < cy]
        below = [y for y in thin if y > cy]
        if not above or not below:
            continue
        top = max(above)
        cands = [y for y in below if y > top + 2.0 * th]
        bottom = min(cands) if cands else max(below)
        if bottom - top < 2.2 * th:
            continue

        cell_h = bottom - top
        cell_w = int(round(1.42 * cell_h))
        if cell_w < 20:
            continue
        # Click cell ka approx right edge
        click_right = cx + int(cell_w * 0.4)
        left_limit = max(0, click_right - 6 * cell_w)
        band = gray[top + 2:bottom - 1, :]
        cols = (band < 180).mean(axis=0)
        # strip ka left border: koi bhi column jo kaafi bharose se dark ho
        strong = [x for x in range(left_limit, max(left_limit + 1, cx - int(0.5 * cell_w)))
                  if cols[x] > 0.55]
        left = min(strong) if strong else max(0, cx - 3 * cell_w - int(0.5 * cell_w))
        n = max(1, int(round((click_right - left) / float(cell_w))))
        n = min(n, 8)
        cells = []
        for k in range(n):
            x1 = left + k * cell_w
            x2 = x1 + cell_w
            cells.append((int(x1) + 2, top + 3, int(x2) - 2, bottom - 2))
        if len(cells) >= 2:
            return cells, (left, top, left + n * cell_w, bottom)
    return [], None


def detect_strip(gray, click_w, arr=None, fast=False):
    """
    'Click' word ke aas-paas CAPTCHA strip dhoondho.
    Adaptive: kai thresholds + Otsu try hote hain (light/antialiased borders
    par bhi kaam kare), sab fail ho to graph-paper fallback.
    fast=True -> sirf pehle 2 threshold, fallback skip (page ke text candidates
    par 350 ms barbaad nahi hota; asli CAPTCHA pehle hi threshold me mil jata hai).
    """
    global STRIP_FAIL
    th = max(9, int(click_w['h']))
    cx = int(click_w['x'] + click_w['w'] / 2)
    cy = int(click_w['y'] + click_w['h'] / 2)

    # thresholds: Otsu (local) + kuch absolute
    levels = []
    try:
        wx0 = max(0, cx - int(10 * th)); wx1 = min(gray.shape[1], cx + int(6 * th))
        wy0 = max(0, cy - int(8 * th)); wy1 = min(gray.shape[0], cy + int(8 * th))
        patch = gray[wy0:wy1, wx0:wx1]
        if patch.size:
            otsu, _ = cv2.threshold(patch, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            levels.append(int(otsu))
    except Exception:
        pass
    for t in (125, 150, 110, 165, 95, 180):
        if t not in levels:
            levels.append(t)

    if fast:
        levels = levels[:2]

    best = None
    for thr in levels:
        cells, strip = _strip_with_threshold(gray, click_w, thr)
        if not cells:
            continue
        n = len(cells)
        if n < 2 or n > 9:
            continue
        score = (min(n, 6), strip[3] - strip[1])   # zyada cells + lambi strip
        if best is None or score > best[0]:
            best = (score, cells, strip, thr)

    if best is not None:
        STRIP_FAIL = f'thr={best[3]}'
        return best[1], best[2]

    if fast:
        STRIP_FAIL = 'fast-scan: dividers nahi mile'
        return [], None

    # last resort
    for thr in levels[:3]:
        cells, strip = _fallback_cells(gray, click_w, thr)
        if cells:
            STRIP_FAIL = f'fallback (thr={thr})'
            return cells, strip

    # last resort 2: page ke background color se strip + barabar cells
    if arr is not None:
        cells, strip = _strip_by_bg(arr, click_w)
        if cells:
            STRIP_FAIL = 'bg-color fallback'
            return cells, strip

    STRIP_FAIL = 'lines/dividers nahi mile (thr try kiye: ' + ','.join(map(str, levels[:4])) + ')'
    return [], None


def _strip_by_bg(arr, click_w):
    """
    LAST RESORT: lines/dividers bilkul na mile to page ke background color se
    strip ka box nikalo (CAPTCHA cells page se alag rang ke hote hain).
    Phir cells barabar hisson me baant do — clue cell (Click wali) exact baithti hai.
    """
    H, W = arr.shape[:2]
    th = max(9, int(click_w['h']))
    cx = int(click_w['x'] + click_w['w'] / 2)
    cy = int(click_w['y'] + click_w['h'] / 2)

    # page ka sabse common color (mode)
    small = arr[::3, ::3].reshape(-1, 3).astype(np.int16)
    q = (small // 8) * 8
    uniq, cnt = np.unique(q, axis=0, return_counts=True)
    page = uniq[int(np.argmax(cnt))]
    diff = np.abs(arr.astype(np.int16) - page).max(axis=2)
    mask = (diff > 14).astype(np.uint8)

    # poore mask par components (fail path hai, ek baar chalna theek hai)
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask)
    if n <= 1:
        return [], None
    # click word ka component, warna sabse bada
    idx = int(lab[min(H - 1, max(0, cy)), min(W - 1, max(0, cx))])
    if idx == 0:
        idx = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    x_ = int(st[idx, cv2.CC_STAT_LEFT])
    y_ = int(st[idx, cv2.CC_STAT_TOP])
    w_ = int(st[idx, cv2.CC_STAT_WIDTH])
    h_ = int(st[idx, cv2.CC_STAT_HEIGHT])
    if w_ < 2 * th or h_ < 2 * th:
        return [], None
    strip = (x_, y_, x_ + w_, y_ + h_)

    cell_w = 1.45 * h_
    k = int(round(w_ / cell_w))
    k = max(2, min(8, k))
    cw = w_ / float(k)
    cells = []
    for i in range(k):
        a = int(round(x_ + i * cw))
        b = int(round(x_ + (i + 1) * cw))
        cells.append((a, y_, b, y_ + h_))
    # Click word kis cell me hai — wahi clue cell.
    # Clue cell hamesha AAKHRI hotli hai -> uske right ki (timer) cells hata do.
    tgt = next((i for i, c in enumerate(cells) if c[0] <= cx <= c[2]), None)
    if tgt is None:
        return [], None
    cells = cells[:tgt + 1]
    if len(cells) < 2:
        return [], None
    return cells, strip


def find_captcha_layout(gray, words, arr=None):
    """
    Page par kai 'Click' ho sakte hain (ads me bhi). Har candidate ke liye
    strip dhoondhne ki koshish karo — jo asli CAPTCHA hai wahi lines dega.
    Return: (click_word, cells, strip, n_candidates)
    """
    cands = []
    for w in words:
        t = _clean(w['text'])
        if 'click' in t and w['h'] >= 6:
            cands.append(w)
    if not cands:
        return None, [], None, 0

    gos = [w for w in words
           if _clean(w['text']) in ('go', 'g0')
           or (_clean(w['text']).startswith('go') and len(_clean(w['text'])) <= 3)]

    # pehle wahi candidates jinke paas 'Go' hai (CAPTCHA me Click+Go paas hote hain),
    # phir chhote text wale (ad text bada hota hai)
    scored = []
    for c in cands:
        ccx, ccy = c['x'] + c['w'] / 2, c['y'] + c['h'] / 2
        d = 1e9
        for g in gos:
            d = min(d, abs(g['x'] + g['w'] / 2 - ccx) + abs(g['y'] + g['h'] / 2 - ccy))
        near_go = 1 if d < 16 * max(8, c['h']) else 0
        scored.append((near_go, -c['h'], -d, c))
    scored.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)

    best = None
    for _, _, _, c in scored:
        cells, strip = detect_strip(gray, c, arr=arr)
        if not cells:
            continue
        has_go = any(cell_has_word(cc, g) for cc in cells for g in gos)
        n = len(cells)
        score = (1 if has_go else 0, 1 if 3 <= n <= 7 else 0, n * 100 - int(c['h']))
        if best is None or score > best[0]:
            best = (score, c, cells, strip)
        if has_go and 3 <= n <= 7:
            break          # pehla hi pakka candidate -> ruk jao (fast)
    if best is None:
        return None, [], None, len(cands)
    return best[1], best[2], best[3], len(cands)


def cell_has_word(cell, word, pad=4):
    if word is None:
        return False
    wx, wy = word['x'] + word['w'] / 2, word['y'] + word['h'] / 2
    return (cell[0] - pad <= wx <= cell[2] + pad) and (cell[1] - pad <= wy <= cell[3] + pad)


# ==================== SHAPE EXTRACTION ====================
def bold_shape(cell_rgb, blank_boxes=(), min_frac=0.008, max_frac=0.55):
    """
    Cell me se 'bold colored shape' nikalo.
    Grid lines aur background grayscale hote hain -> colorfulness se ignore.
    Shapes chhote blocks se bane hote hain -> CLOSE se jodte hain.
    """
    c = cell_rgb.copy()
    for (bx1, by1, bx2, by2) in blank_boxes:
        x1 = max(0, int(bx1)); y1 = max(0, int(by1))
        x2 = min(c.shape[1], int(bx2)); y2 = min(c.shape[0], int(by2))
        if x2 > x1 and y2 > y1:
            c[y1:y2, x1:x2] = 240
    if c.size == 0:
        return None
    cf = c.max(axis=2).astype(np.int16) - c.min(axis=2).astype(np.int16)
    m = (cf > 45).astype(np.uint8) * 255
    if not m.any():
        return None
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE,
                         cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN,
                         cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    if n <= 1:
        return None
    cell_area = m.shape[0] * m.shape[1]
    best, best_area = None, 0
    for i in range(1, n):
        a = st[i, cv2.CC_STAT_AREA]
        if min_frac * cell_area <= a <= max_frac * cell_area and a > best_area:
            best, best_area = i, a
    if best is None:
        return None
    return np.where(lab == best, 255, 0).astype(np.uint8)


def shape_sig(mask, size=80):
    if mask is None:
        return None
    pts = cv2.findNonZero(mask)
    if pts is None:
        return None
    x, y, w, h = cv2.boundingRect(pts)
    if w < 3 or h < 3:
        return None
    part = mask[y:y + h, x:x + w]
    s = max(w, h)
    canvas = np.zeros((s, s), np.uint8)
    canvas[(s - h) // 2:(s - h) // 2 + h, (s - w) // 2:(s - w) // 2 + w] = part
    return cv2.resize(canvas, (size, size), interpolation=cv2.INTER_AREA)


def _rotate(mask, angle):
    h, w = mask.shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(mask, M, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)


def iou(a, b):
    A, B = a > 128, b > 128
    u = (A | B).sum()
    return float((A & B).sum()) / u if u else 0.0


def rotated_variants(sig, step=10):
    return [_rotate(sig, ang) for ang in range(0, 360, step)]


def best_match(target_variants, cand_sig):
    """Target ko ghumaya hua maanke best IoU. Shapes rotate ho sakte hain."""
    if cand_sig is None:
        return 0.0, 0
    best, best_ang = 0.0, 0
    for k, tv in enumerate(target_variants):
        v = iou(tv, cand_sig)
        if v > best:
            best, best_ang = v, k * 10
    return best, best_ang


# ==================== SOLVE ====================
def _as_arr(frame_rgb):
    """PIL frame ho to ek hi baar numpy me badlo — ndarray aaye to copy na karo."""
    return frame_rgb if isinstance(frame_rgb, np.ndarray) else np.array(frame_rgb)


def _red_click_words(arr, max_words=24):
    """
    OCR ne 'Click' nahi padha (laal chhota text) to bhi geometry se dhoondho.
    Surf Bash me clue ka label laal hota hai — isliye OCR fail ho jaye to bhi
    CAPTCHA deta hai (kaafi screens par Tesseract ise miss kar deta hai).
    """
    if arr is None or not isinstance(arr, np.ndarray) or not arr.size:
        return []
    try:
        a = arr.astype(np.int16)
        r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        mask = ((r > 110) & (r - g > 60) & (r - b > 60)).astype(np.uint8)
        if not mask.any():
            return []
        n, _lab, st, _ = cv2.connectedComponentsWithStats(mask)
    except Exception:
        return []
    comps = [(int(x), int(y), int(w), int(h)) for x, y, w, h, ar in st[1:]
             if ar >= 6 and 6 <= h <= 34 and w <= 60]
    if not comps:
        return []
    groups = []
    for x, y, w, h in sorted(comps, key=lambda c: (c[1], c[0])):
        for grp in groups:
            gx0, gy0, gx1, gy1 = grp['box']
            gh = gy1 - gy0
            same_line = abs((y + h / 2.0) - (gy0 + gh / 2.0)) <= max(3, 0.6 * max(h, gh))
            near = -4 <= (x - gx1) <= max(7, 0.9 * max(gh, h))
            if same_line and near:
                grp['box'] = (min(gx0, x), min(gy0, y),
                              max(gx1, x + w), max(gy1, y + h))
                grp['n'] += 1
                break
        else:
            groups.append({'box': (x, y, x + w, y + h), 'n': 1})
    out = []
    for grp in groups:
        x0, y0, x1, y1 = grp['box']
        w, h = x1 - x0, y1 - y0
        if grp['n'] < 3 or not (20 <= w <= 130) or not (8 <= h <= 34):
            continue
        if w / max(1.0, h) < 1.2:
            continue
        out.append({'text': 'click', 'x': float(x0), 'y': float(y0),
                    'w': float(w), 'h': float(h), 'red': True})
    # ek line par kai laal words = page ka text (jaise "Credit Earned! (18 Credits)")
    # CAPTCHA ka 'Click' label akela hota hai -> use pehle rakho
    for d in out:
        cy = d['y'] + d['h'] / 2.0
        # ⚠️ sirf PAAS wala laal word hi "same line" maana jata hai. 2-3 window ek
        # row me hon to unke 'Click' labels bhi ek hi line par aate hain — unhe
        # page-text samajh ke phenkna galat tha (isi se 6 CAPTCHA me se 3 hi milte the).
        near_x = 4.0 * max(d['h'], 1.0)
        same = sum(1 for o in out if o is not d
                   and abs((o['y'] + o['h'] / 2.0) - cy) <= 0.7 * max(d['h'], o['h'])
                   and (abs(o['x'] - (d['x'] + d['w'])) <= near_x
                        or abs(d['x'] - (o['x'] + o['w'])) <= near_x))
        d['solo'] = same == 0
    out.sort(key=lambda d: (not d['solo'], d['y']))
    return out[:max_words]


def save_dump(arr, words, found=None, tag='fail', note=''):
    """
    Debug ke liye ek annotated screenshot — kya dikha, kaha dhoondha.
    (User ise bhej de to pata chal jata hai detection kyu fail hui.)
    """
    try:
        img = np.array(arr).copy()
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
        for w in (words or []):
            x, y = int(w['x']), int(w['y'])
            ww, hh = int(w['w']), int(w['h'])
            col = (255, 140, 0) if w.get('red') else (0, 160, 0)
            cv2.rectangle(img, (x, y), (x + ww, y + hh), col, 1)
        for f in (found or []):
            x0, y0, x1, y1 = [int(v) for v in f['strip']]
            cv2.rectangle(img, (x0, y0), (x1, y1), (0, 0, 255), 2)
            cv2.putText(img, f"cap {f.get('score', '')}", (x0, max(12, y0 - 4)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1, cv2.LINE_AA)
        path = f"clicker_dump_{tag}.png"
        Image.fromarray(img).save(path)
        return path
    except Exception:
        return None


def analyse(frame_rgb, region=None, words=None, go_required=True,
            click_word=None, check_go=False, box_rel=None):
    """
    Ek frame analyse karo.
    click_word diya ho to OCR skip hota hai (fast tracking).
    check_go=True par 'Go' ka chhota crop se pata chalta hai.
    Return dict: status ('ok','no_click','no_strip','no_boxes','no_target','wait_go')
    """
    arr = _as_arr(frame_rgb)
    if region:
        x, y, w, h = region
        arr = arr[max(0, y):y + h, max(0, x):x + w]
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)

    pre_cells = pre_strip = None
    n_cand = 0
    if click_word is not None:
        click_w, go_w = click_word, None
        words = words or []
    else:
        if words is None:
            words = locate_words(Image.fromarray(arr))
        words = list(words or [])
        if find_word(words, 'click') is None:
            words = words + _red_click_words(arr)
        go_w = find_word_exact(words, 'go', min_conf_h=10)
        # saare 'click' candidates me se wahi lo jo asli strip deta hai
        click_w, pre_cells, pre_strip, n_cand = find_captcha_layout(gray, words, arr=arr)
        if click_w is None:
            return {'status': 'no_click' if n_cand == 0 else 'no_strip',
                    'words': words, 'n_candidates': n_cand}
    if click_w is None:
        return {'status': 'no_click', 'words': words}

    if pre_cells:
        cells, strip = pre_cells, pre_strip
    else:
        cells, strip = detect_strip(gray, click_w, arr=arr)
    if not cells:
        return {'status': 'no_strip', 'click': click_w, 'go': go_w, 'words': words}

    target_idx = next((i for i, c in enumerate(cells) if cell_has_word(c, click_w)), None)
    if target_idx is None:
        return {'status': 'no_strip', 'click': click_w, 'go': go_w, 'words': words,
                'cells': cells}

    # clue (Click) cell ke andar koi bhi 'Go' word asli GO nahi hota — wahan target
    # shape hota hai (bada blue "G"), OCR use 'Go' padh sakta hai -> 1s me click ho jata tha
    if go_w is not None and cell_has_word(cells[target_idx], go_w):
        go_w = None

    if box_rel is not None:
        # cached layout: kaun se cells answer-boxes hain (Go cell exclude rahega)
        box_idx = [target_idx + r for r in box_rel if 0 <= target_idx + r < len(cells)]
    else:
        go_idx = next((i for i, c in enumerate(cells) if cell_has_word(c, go_w)), None)
        if go_idx is None:
            go_idx = _go_blob_cell(arr, cells, target_idx)   # OCR fail -> blob se
        box_idx = [i for i in range(len(cells)) if i != target_idx and i != go_idx]
    if not box_idx:
        return {'status': 'no_boxes', 'cells': cells, 'click': click_w, 'go': go_w,
                'words': words}

    # Target shape (Click text ko blank karke)
    tc = cells[target_idx]
    tcrop = arr[tc[1]:tc[3], tc[0]:tc[2]]
    blanks = [(click_w['x'] - tc[0] - 4, click_w['y'] - tc[1] - 4,
               click_w['x'] - tc[0] + click_w['w'] + 4, click_w['y'] - tc[1] + click_w['h'] + 4)]
    tsig = shape_sig(bold_shape(tcrop, blank_boxes=blanks))
    target_missing = tsig is None
    variants = [] if target_missing else rotated_variants(tsig, 10)

    # Naya (doodle) type: clue glyph ko chamfer-distance se match karte hain
    clue_mask = glyph_extract(tcrop, blank_boxes=blanks)
    clue_norm = glyph_norm(clue_mask) if clue_mask is not None else None
    clue_holes = glyph_holes(clue_mask) if clue_mask is not None else 0

    scores, angs, sigs, iou_scores, glyph_scores = [], [], [], [], []
    for i in box_idx:
        c = cells[i]
        ccrop = arr[c[1]:c[3], c[0]:c[2]]
        csig = shape_sig(bold_shape(ccrop))
        if target_missing:
            s, ang = 0.0, 0
        else:
            s, ang = best_match(variants, csig)
        gs = 0.0
        if clue_norm is not None:
            try:
                gs = glyph_score(clue_norm, clue_holes,
                                 glyph_extract(ccrop))
            except Exception:
                gs = 0.0
        iou_scores.append(s); glyph_scores.append(gs)
        scores.append(_fuse(s, gs))
        angs.append(ang); sigs.append(csig)

    # 'Go' / timer check — SIRF timer-slot se. Poori screen ka OCR word use nahi
    # karte warna ad ya countdown digit (9,8,7) bhi "Go" ban jata hai.
    go_here = False
    slot_st, slot_txt = '', ''
    slot_debug = {}
    if check_go:
        anchor = cells[target_idx]
        st_global = (anchor[2], strip[1], anchor[2], strip[3])
        if region:
            st_global = (st_global[0] + region[0], st_global[1] + region[1],
                         st_global[2] + region[0], st_global[3] + region[1])
        try:
            slot_st, slot_txt = go_state(frame_rgb, st_global,
                                         detail=slot_debug)
            go_here = (slot_st == 'go')
        except Exception:
            go_here = False
    else:
        go_here = go_w is not None

    target_missing = (tsig is None) and (clue_norm is None)
    best_local = int(np.argmax(scores))
    ordered = sorted(range(len(scores)), key=lambda i: -scores[i])
    second_score = scores[ordered[1]] if len(ordered) > 1 else 0.0
    margin = scores[ordered[0]] - second_score
    strong = (scores[ordered[0]] >= CONFIG['min_match'] and margin >= CONFIG['min_margin'])
    return {
        'margin': margin, 'strong_match': strong, 'target_missing': target_missing,
        'slot_state': slot_st, 'slot_text': slot_txt,
        'slot_debug': slot_debug,
        # ⚠️ fingerprint GLOBAL coords par (pehle local strip + poori frame mix ho raha
        # tha -> har frame me fp badal jata tha, tool use "naya CAPTCHA" samajh ke
        # baar-baar click kar deta tha)
        'fp': strip_fingerprint(
            frame_rgb,
            (strip[0] + region[0], strip[1] + region[1],
             strip[2] + region[0], strip[3] + region[1]) if region else strip),
        'status': 'ok' if (go_here or not go_required) else 'wait_go',
        'cells': cells, 'strip': strip, 'target_idx': target_idx,
        'box_idx': box_idx, 'box_rel': [i - target_idx for i in box_idx],
        'scores': scores, 'angles': angs,
        'iou_scores': iou_scores, 'glyph_scores': glyph_scores,
        'clue_holes': clue_holes,
        'best_local': best_local, 'best_cell': cells[box_idx[best_local]],
        'best_score': scores[best_local],
        'target_sig': tsig, 'cell_sigs': sigs,
        'click': click_w, 'go': go_w, 'words': words, 'region': region,
    }


def save_debug(frame_rgb, res, tag=''):
    os.makedirs(DEBUG_DIR, exist_ok=True)
    arr = np.array(frame_rgb).copy()
    if res.get('region'):
        rx, ry, rw, rh = res['region']
        arr = arr[ry:ry + rh, rx:rx + rw].copy()
        ox, oy = -rx, -ry
    else:
        ox, oy = 0, 0
    vis = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)

    for i, c in enumerate(res.get('cells', [])):
        x1, y1, x2, y2 = c[0] + ox, c[1] + oy, c[2] + ox, c[3] + oy
        color = (0, 255, 255) if i == res.get('target_idx') else (255, 0, 0)
        cv2.rectangle(vis, (x1, y1), (x2, y2), color, 2)
        cv2.putText(vis, f'c{i+1}', (x1 + 4, y1 + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)
    bc = res.get('best_cell')
    if bc:
        cv2.rectangle(vis, (bc[0] + ox, bc[1] + oy), (bc[2] + ox, bc[3] + oy), (0, 200, 0), 3)
        cv2.putText(vis, f'PICK {res["best_score"]:.2f}',
                    (bc[0] + ox + 4, bc[3] + oy - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 200, 0), 2)

    # shapes panel (target + candidates)
    panels = [('T', res.get('target_sig'))]
    for k, s in zip(res.get('box_idx', []), res.get('cell_sigs', [])):
        panels.append((f'c{k+1}', s))
    ph = 90
    n_panels = max(1, len(panels))
    panel = np.full((ph, ph * n_panels, 3), 30, np.uint8)
    for i, (name, s) in enumerate(panels):
        if s is None:
            continue
        small = cv2.resize(s, (ph - 10, ph - 10), interpolation=cv2.INTER_AREA)
        panel[5:ph - 5, i * ph + 5:i * ph + ph - 5] = cv2.cvtColor(small, cv2.COLOR_GRAY2BGR)
        cv2.putText(panel, name, (i * ph + 6, ph - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 0), 1)
    # panel ko image jitni chaudi karo
    if panel.shape[1] < vis.shape[1]:
        pad = np.full((ph, vis.shape[1] - panel.shape[1], 3), 30, np.uint8)
        panel = np.hstack([panel, pad])
    else:
        panel = panel[:, :vis.shape[1]]
    out = np.vstack([vis, panel])
    fname = os.path.join(DEBUG_DIR, f'debug_{tag}_{time.strftime("%H%M%S")}.png')
    cv2.imwrite(fname, out)

    # cells na mile to 'Click' ke aas-paas ka zoom crop bhi save karo
    if not res.get('cells') and res.get('click') is not None:
        cw = res['click']
        th = max(9, int(cw['h']))
        h_, w_ = arr.shape[:2]
        x0 = max(0, int(cw['x'] - 22 * th)); x1 = min(w_, int(cw['x'] + 14 * th))
        y0 = max(0, int(cw['y'] - 6 * th)); y1 = min(h_, int(cw['y'] + 10 * th))
        if x1 - x0 > 20 and y1 - y0 > 20:
            crop = arr[y0:y1, x0:x1]
            big = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_LANCZOS4)
            big = cv2.cvtColor(big, cv2.COLOR_RGB2BGR)
            cv2.putText(big, "Click yahan mila - yahi area hai", (8, 24),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
            fname2 = os.path.join(DEBUG_DIR, f'debug_{tag}_area_{time.strftime("%H%M%S")}.png')
            cv2.imwrite(fname2, big)
            return fname + ' + ' + fname2
    return fname


def _fuse(iou_s, glyph_s):
    """Purana grid-shape IoU + naya clue-glyph chamfer score ko milao."""
    w = float(CONFIG.get('glyph_weight', 0.65))
    if glyph_s is None or glyph_s <= 0.0:
        return iou_s
    return (1.0 - w) * iou_s + w * glyph_s


# ==================== CLUE GLYPH MATCH (chamfer) ====================
# Naya CAPTCHA type: 3 doodle cells + "Click" cell jisme ek clue glyph hota hai.
# Clue cell ka glyph saaf hota hai; doodle cell me wahi glyph tirchha / dashed /
# doosre rang me hota hai. Isliye plain IoU ki jagah "chamfer distance"
# (stroke ka nazdeeki fasla) — style, dash aur thickness se kam farak padta hai.
# Hole-count se round glyphs (@, d, $, R) cross glyphs (X, +, \) se alag hote hain.

_GLYPH_SIZE = 48
_GLYPH_ANGLES = tuple(range(-90, 91, 15))   # doodle kisi bhi angle par ghumaya ho sakta hai


def _glyph_ink(sub):
    """Ink = rangeen pixels (grid lines grey hote hain) ya bahut dark pixels."""
    a = sub.astype(np.int16)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    gray = 0.299 * r + 0.587 * g + 0.114 * b
    m = (((mx - mn) > 45) | (gray < 110)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((2, 2), np.uint8))
    # 1px ki dashed lines / grid noise OPEN se hat jati hain (glyph ki strokes moti)
    return cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))


def glyph_extract(cell_rgb, blank_boxes=(), min_frac=0.40, pad=3):
    """
    Cell ka sabse bada glyph (doodle) nikalo.
    Grid lines / chhote dots / decoration chhod dete hain (area < 40% of biggest).
    blank_boxes cell ke ANDAR ke local (x1,y1,x2,y2) hain — jaise laal 'Click' text.
    """
    if cell_rgb is None or getattr(cell_rgb, 'size', 0) == 0:
        return None
    h, w = cell_rgb.shape[:2]
    if h <= 2 * pad + 8 or w <= 2 * pad + 8:
        return None
    sub = cell_rgb[pad:h - pad, pad:w - pad]
    m = _glyph_ink(sub)
    for (bx1, by1, bx2, by2) in blank_boxes:
        ax1 = int(max(0, bx1 - pad)); ay1 = int(max(0, by1 - pad))
        ax2 = int(min(m.shape[1], bx2 - pad)); ay2 = int(min(m.shape[0], by2 - pad))
        if ax2 > ax1 and ay2 > ay1:
            m[ay1:ay2, ax1:ax2] = 0
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    if n <= 1:
        return None
    areas = [int(st[i, cv2.CC_STAT_AREA]) for i in range(1, n)]
    amax = max(areas) if areas else 0
    total = int(m.sum())
    keep = np.zeros_like(m)

    if total > 0 and amax >= 0.45 * total:
        # ---- glyph solid hai: sabse bada blob hi glyph ----
        for i in range(1, n):
            area = int(st[i, cv2.CC_STAT_AREA])
            hh = int(st[i, cv2.CC_STAT_HEIGHT])
            ww = int(st[i, cv2.CC_STAT_WIDTH])
            if area >= max(60, int(amax * min_frac)) and hh >= 8 and ww >= 3:
                keep[lab == i] = 1
    else:
        # ---- glyph DOTTED / DASHED hai (image-11 type): dilate se dots jodo,
        #      phir sabse bada COMPACT cluster chuno. Lambi dashed decorative
        #      lines (aspect > 3.2 ya poore cell me faili) reject ho jati hain.
        md = cv2.dilate(m, np.ones((5, 5), np.uint8))
        n2, lab2, st2, _ = cv2.connectedComponentsWithStats(md)
        hcell, wcell = m.shape
        best_i, best_a = None, 0
        for i in range(1, n2):
            a = int(st2[i, cv2.CC_STAT_AREA])
            ww = int(st2[i, cv2.CC_STAT_WIDTH])
            hh = int(st2[i, cv2.CC_STAT_HEIGHT])
            if hh < 10 or ww < 6:
                continue
            asp = ww / float(max(1, hh))
            if asp < 0.20 or asp > 3.2:
                continue
            if ww > 0.90 * wcell or hh > 0.90 * hcell:
                continue
            if a > best_a:
                best_i, best_a = i, a
        if best_i is None:
            # kuch compact nahi mila -> sabse bada raw component (purana tareeka)
            for i in range(1, n):
                area = int(st[i, cv2.CC_STAT_AREA])
                hh = int(st[i, cv2.CC_STAT_HEIGHT])
                ww = int(st[i, cv2.CC_STAT_WIDTH])
                if area >= max(60, int(amax * min_frac)) and hh >= 8 and ww >= 3:
                    keep[lab == i] = 1
        else:
            keep = ((lab2 == best_i).astype(np.uint8) & m)
    ys, xs = np.where(keep)
    if len(xs) < 40:
        return None
    return keep[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def glyph_norm(m, size=_GLYPH_SIZE, padn=5):
    """Glyph ko size x size me center karke fit karo (aspect same rakho)."""
    h, w = m.shape
    s = (size - 2 * padn) / float(max(h, w))
    r = cv2.resize(m.astype(np.float32),
                   (max(1, int(round(w * s))), max(1, int(round(h * s)))),
                   interpolation=cv2.INTER_AREA)
    out = np.zeros((size, size), np.float32)
    oy = (size - r.shape[0]) // 2
    ox = (size - r.shape[1]) // 2
    out[oy:oy + r.shape[0], ox:ox + r.shape[1]] = r
    return (out > 0.35).astype(np.float32)


def glyph_holes(m):
    """Bandi loops (@, d, $, R) — round glyphs ko cross glyphs se alag karta hai."""
    cnts, hier = cv2.findContours((m > 0).astype(np.uint8),
                                  cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    n = 0
    if hier is not None:
        for i in range(len(cnts)):
            if hier[0][i][3] != -1 and cv2.contourArea(cnts[i]) >= 25:
                n += 1
    return n


def _glyph_rot(m, ang):
    if not ang:
        return m
    M = cv2.getRotationMatrix2D((m.shape[1] / 2.0, m.shape[0] / 2.0), ang, 1.0)
    return (cv2.warpAffine(m, M, (m.shape[1], m.shape[0]),
                           flags=cv2.INTER_NEAREST) > 0.5).astype(np.float32)


def glyph_chamfer(a, b):
    """Symmetric chamfer distance (kam = milta-julta)."""
    da = cv2.distanceTransform((1 - a).astype(np.uint8), cv2.DIST_L2, 3)
    db = cv2.distanceTransform((1 - b).astype(np.uint8), cv2.DIST_L2, 3)
    d1 = float(da[b > 0].mean()) if (b > 0).any() else 99.0
    d2 = float(db[a > 0].mean()) if (a > 0).any() else 99.0
    return 0.5 * (d1 + d2)


def glyph_similarity(a, b, angles=_GLYPH_ANGLES):
    """0..1 — best rotation par chamfer similarity."""
    best = 99.0
    for ang in angles:
        best = min(best, glyph_chamfer(a, _glyph_rot(b, ang)))
        if best <= 0.4:
            break
    return 1.0 / (1.0 + best)


def glyph_score(clue_norm, clue_holes, cand_mask):
    """Ek candidate glyph ka score (0..1)."""
    if cand_mask is None:
        return 0.0
    sim = glyph_similarity(clue_norm, glyph_norm(cand_mask))
    dh = abs(clue_holes - glyph_holes(cand_mask))
    hole_bonus = 1.0 if dh == 0 else (0.55 if dh == 1 else 0.15)
    return 0.72 * sim + 0.28 * hole_bonus



def choose_box(res):
    """
    Kaunsa box click karna hai:
      - clue ka strong match mila -> wahi box  ('match')
      - match dhundhla -> phir bhi SABSE ZYADA score wala box  ('guess')
        (random box kabhi nahi — galat jagah click nahi karna)
    Return: (cell_index, reason, score)
    """
    scores = res.get('scores') or []
    boxes = res.get('box_idx') or []
    if not boxes:
        return None, 'no_boxes', 0.0
    best_local = int(np.argmax(scores)) if scores else 0
    best_score = scores[best_local] if scores else 0.0
    if res.get('strong_match'):
        return boxes[best_local], 'match', best_score
    # User ka rule: clue match na mile to 3 box me se koi bhi random — par sirf
    # CAPTCHA ke andar (screen par random jagah kabhi nahi).
    return random.choice(boxes), 'random', best_score


def print_scores(res):
    names = [f'Box{k+1}' for k in range(len(res['scores']))]
    parts = [f"{n}={s:.2f}" for n, s in zip(names, res['scores'])]
    log(f"🔍 {len(res['scores'])} boxes: " + '  '.join(parts) +
        f"  → best {names[res['best_local']]} ({res['best_score']:.2f})")
    g = res.get('glyph_scores') or []
    if any(g):
        log("   clue glyph: " + '  '.join(f"{n}={v:.2f}" for n, v in zip(names, g))
            + f"  (clue holes={res.get('clue_holes')})")
    if res['best_score'] < CONFIG['min_confidence']:
        log(f"{C.YELLOW}⚠️  Confidence kam hai — shayad sahi box na ho{C.RESET}")



# ==================== TIMER / GO SLOT ====================
_SLOT_CACHE = {}
_SLOT_OCR_LAST = [0.0]      # OCR bahut mehnga hai (~0.2-0.5s) — rate limit
_SLOT_OCR_GAP = 0.30


def _blue_components(sub):
    """Blue blobs (letters/digits) — raw, bina jode."""
    if sub is None or sub.size == 0:
        return []
    a = sub.astype(np.int16)
    blue = ((a[:, :, 2] - a[:, :, 0] > 60) & (a[:, :, 2] - a[:, :, 1] > 40))
    if not blue.any():
        return []
    n, lab, st, _ = cv2.connectedComponentsWithStats(blue.astype(np.uint8) * 255)
    out = []
    for i in range(1, n):
        a_ = int(st[i, cv2.CC_STAT_AREA])
        if a_ < 25:                      # chhote dots/nodes ignore
            continue
        x_, y_ = int(st[i, cv2.CC_STAT_LEFT]), int(st[i, cv2.CC_STAT_TOP])
        w_, h_ = int(st[i, cv2.CC_STAT_WIDTH]), int(st[i, cv2.CC_STAT_HEIGHT])
        out.append({'x': x_, 'y': y_, 'w': w_, 'h': h_, 'area': a_,
                    'mask': blue[y_:y_ + h_, x_:x_ + w_].astype(np.uint8)})
    return out


def _ink_components(sub):
    """
    Slot me likha kisi bhi color ka ink (blue / green / black / red ...).
    Pehle sirf *blue* dhoondha jata tha — agar site "GO" ko doosre color me
    likhe to blob hi nahi milta aur kabhi click na hota.
    Background window ke median se liya jata hai (light cream / halka color bhi chalega).
    """
    if sub is None or sub.size == 0:
        return []
    a = sub.astype(np.float32)
    gray = 0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]
    med = float(np.median(gray))
    thr = min(205.0, med - 45.0)
    ink = gray < thr
    if not ink.any():
        return []
    H, W = ink.shape
    n, lab, st, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8) * 255)
    out = []
    for i in range(1, n):
        area = int(st[i, cv2.CC_STAT_AREA])
        if area < 25:
            continue
        x_, y_ = int(st[i, cv2.CC_STAT_LEFT]), int(st[i, cv2.CC_STAT_TOP])
        w_, h_ = int(st[i, cv2.CC_STAT_WIDTH]), int(st[i, cv2.CC_STAT_HEIGHT])
        if w_ < 3 or h_ < 5:
            continue
        out.append({'x': x_, 'y': y_, 'w': w_, 'h': h_, 'area': area,
                    'mask': ink[y_:y_ + h_, x_:x_ + w_].astype(np.uint8)})
    return out


def _holes(mask):
    """Glyph ke andar kitne band (hole) hain — 'O'/'0' me 1, 'G'/'1' me 0."""
    if mask is None or mask.size == 0:
        return 0
    n, lab, st, _ = cv2.connectedComponentsWithStats((1 - mask).astype(np.uint8))
    H, W = mask.shape
    h = 0
    for i in range(1, n):
        x, y = int(st[i, cv2.CC_STAT_LEFT]), int(st[i, cv2.CC_STAT_TOP])
        w_, h_ = int(st[i, cv2.CC_STAT_WIDTH]), int(st[i, cv2.CC_STAT_HEIGHT])
        if x <= 0 or y <= 0 or x + w_ >= W or y + h_ >= H:
            continue                      # bahar wala background
        if st[i, cv2.CC_STAT_AREA] >= 6:
            h += 1
    return h


def strip_fingerprint(frame_rgb, strip):
    """Poore CAPTCHA strip ka chhota fingerprint — naya CAPTCHA aaya ya nahi, pata chale."""
    arr = _as_arr(frame_rgb)
    H, W = arr.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in strip]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(W, x1), min(H, y1)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    g = cv2.cvtColor(arr[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
    g = cv2.resize(g, (48, 12), interpolation=cv2.INTER_AREA).astype(np.float32)
    return g


def fp_diff(a, b):
    """Do fingerprint me average difference (0 = bilkul same)."""
    if a is None or b is None:
        return 99.0
    return float(np.abs(a - b).mean())


def _slot_verdict(comps):
    """
    Fast geometry verdict: 'go' / 'timer' / None (confuse -> OCR).
    """
    if not comps:
        return 'empty'
    if len(comps) == 1:
        c = comps[0]
        ratio = c['w'] / max(1.0, c['h'])
        if ratio > 1.35:
            return 'go'            # 'GO' ek saath juda hua (chauda)
        if ratio < 1.10:
            return 'timer'         # akela digit (9/8/7)
        return None                # beech ka case -> OCR
    if len(comps) == 2:
        a, b = comps
        w_ratio = min(a['w'], b['w']) / max(1.0, max(a['w'], b['w']))
        h_ratio = min(a['h'], b['h']) / max(1.0, max(a['h'], b['h']))
        holes = _holes(a.get('mask')) + _holes(b.get('mask'))
        # 2 digits (10/11/12): lagbhag barabar, ya dono bhare hue
        if w_ratio < 0.5:
            return 'timer'
        if holes == 0:
            return 'timer'         # '11' / '17' — dono me hole nahi
        if h_ratio >= 0.85:
            return None            # barabar height = digits (18/19) ya GO caps -> OCR
        if h_ratio >= 0.35:
            return 'go'            # 'G' badi + 'o' chhoti (asli GO aisa hi hota hai)
        return None                # bahut mismatch -> OCR
    return 'timer'                 # 3+ glyphs = digits/numbers


def _slot_is_go(comps):
    """
    Geometry se: timer (9/8/10/11...) hai ya "GO"?
      1 glyph : patla (w/h <= 1.10) = digit   | chauda = "GO"
      2 glyph : 'G'+'o' -> chaudai lagbhag barabar + ek hole ('o')
                '10'/'11' -> widths mismatch ya dono me hole nahi
    """
    if not comps:
        return False
    if len(comps) == 1:
        c = comps[0]
        return (c['w'] / max(1.0, c['h'])) > 1.10
    if len(comps) == 2:
        a, b = comps
        w_ratio = min(a['w'], b['w']) / max(1.0, max(a['w'], b['w']))
        h_ratio = min(a['h'], b['h']) / max(1.0, max(a['h'], b['h']))
        if w_ratio < 0.35:
            return False                       # '10' jaisa mismatch
        return 0.35 <= h_ratio < 0.85          # digits barabar, 'Go' me o chhoti
    return False


def slot_state(frame_rgb, slot, ocr_cache=None, detail=None, mode='ink'):
    """
    Timer/GO wali jagah ka haal:
      'empty'  — kuch nahi
      'timer'  — countdown digit chal raha hai (CLICK NAHI)
      'go'     — "GO" dikh gaya (CLICK)
    Return: (state, text)

    ⚡ GEOMETRY PEHLE (blob, ~2ms) — OCR sirf tab jab geometry confuse ho.
    (Pehle OCR pehle chalta tha -> har frame ~1s lagta tha, GO late pakda jata tha.)
    """
    arr = _as_arr(frame_rgb)
    H, W = arr.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in slot]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(W, x1), min(H, y1)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return 'empty', ''
    sub = arr[y0:y1, x0:x1]
    slot_h = y1 - y0
    if mode == 'ink':
        # kisi bhi color ka ink — site "GO" kisi bhi rang me likh sakta hai
        # (par border/table ki lines ko chhodna zaroori hai — wo bhi "ink" hain)
        win_w = x1 - x0
        comps = []
        for c in _ink_components(sub):
            # 0.55h se bada glyph = logo/banner ka letter, timer/GO nahi
            if c['h'] < max(6, 0.05 * slot_h) or c['h'] > 0.55 * slot_h:
                continue
            ar = c['w'] / max(1.0, float(c['h']))
            if ar > 6.0 or ar < 0.12:          # line jaisa (bahut lamba/patla)
                continue
            if c['w'] >= 0.75 * win_w:         # poori window jitni line
                continue
            comps.append(c)
    else:
        comps = [c for c in _blue_components(sub)
                 if c['h'] >= max(6, 0.05 * slot_h)]
    if not comps:
        return 'empty', ''
    if detail is not None:
        try:
            detail.update({'blobs': len(comps),
                           'size': f"{max(c['w'] for c in comps)}x{max(c['h'] for c in comps)}",
                           'holes': sum(_holes(c.get('mask')) for c in comps)})
        except Exception:
            pass
    if not comps:
        return 'empty', ''
    # timer/GO ke glyphs paas paas hote hain; page ka doosra blue text
    # (SURF BASH logo, banner) door hota hai -> sirf pehla cluster lo
    comps.sort(key=lambda c: c['x'])
    gap = max(8, int(0.6 * (y1 - y0)))
    cluster = [comps[0]]
    for c in comps[1:]:
        prev = cluster[-1]
        # paas hona chahiye AUR size milta-julta ho (logo ka bada letter
        # 'Go' ke saath nahi judna chahiye — warna 3 glyph = 'timer')
        h_max = max(x['h'] for x in cluster)
        same_scale = (min(h_max, c['h']) / max(1.0, float(max(h_max, c['h']))) >= 0.40)
        if same_scale and c['x'] - (prev['x'] + prev['w']) <= gap:
            cluster.append(c)
        else:
            break
    comps = cluster

    # ⚡ 1) GEOMETRY (fast) — sirf 1 glyph (9/8/7) par bharosa.
    # 2+ glyph = sautan ("10" vs "Go") -> OCR se pakka karo (cached, ek baar)
    state = _slot_verdict(comps) if len(comps) == 1 else None
    if state is not None:
        if ocr_cache is not None:
            # purana sig hata do — warna agle frame me wahi stale sig
            # naya verdict 'resurrect' kar deta tha (GO miss ho jata tha)
            ocr_cache.update({'state': state, 'sig': None, 'text': ''})
        return state, ''

    # 2) geometry confuse -> chhota OCR (sirf jab drawing badli ho)
    #    ⚠️ waqt-based throttle yahan NAHI lagana: countdown digit se GO par
    #    drawing badalte hi purana 'timer' 0.3s tak wapas milta tha ->
    #    GO miss ho jata tha (kai CAPTCHA me click hi nahi hota).
    xs = [c['x'] for c in comps]
    sig = (len(comps), sum(c['area'] for c in comps) // 50,
           min(xs) // 3, min(c['y'] for c in comps) // 3)
    if ocr_cache is not None and ocr_cache.get('sig') == sig and ocr_cache.get('state'):
        return ocr_cache['state'], ocr_cache.get('text', '')

    # ⏱️ OCR rate limit: har 0.3s me sirf ek OCR (warna 8-10 CAPTCHA par
    # har frame second bhar ka ho jata tha -> GO late pakda jata tha)
    if (time.time() - _SLOT_OCR_LAST[0]) < _SLOT_OCR_GAP:
        state = 'go' if _slot_is_go(comps) else 'timer'
        if ocr_cache is not None:
            ocr_cache.update({'state': state, 'sig': None, 'text': ''})
        return state, ''

    text, state = '', None
    _SLOT_OCR_LAST[0] = time.time()
    try:
        # sirf blue glyphs ka bbox (page ka text andar na aaye)
        bx0 = min(c['x'] for c in comps); by0 = min(c['y'] for c in comps)
        bx1 = max(c['x'] + c['w'] for c in comps); by1 = max(c['y'] + c['h'] for c in comps)
        pad = 4
        crop = sub[max(0, by0 - pad):by1 + pad, max(0, bx0 - pad):bx1 + pad]
        if crop.size:
            big_c = cv2.resize(crop, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
            words = ocr_words(Image.fromarray(big_c), upscale=1, psm=7)
            txt = ' '.join(_clean(w['text']) for w in words if w.get('text')).strip()
            text = txt
            if detail is not None:
                detail['ocr_crop'] = crop
            if txt:
                broad = (len(comps) >= 2
                         or (comps[0]['w'] / max(1.0, comps[0]['h'])) > 1.05)
                if ('go' in txt or txt == 'g0') and broad:
                    state = 'go'
                elif re.fullmatch(r'[0-9ils|]{1,3}', txt):
                    state = 'timer'
    except Exception:
        pass

    if state is None:
        state = 'go' if _slot_is_go(comps) else 'timer'

    if ocr_cache is not None:
        ocr_cache.update({'sig': sig, 'state': state, 'text': text,
                          't': time.time()})
    return state, text


def go_state(frame_rgb, strip, detect_fn=None, allow_ocr=True, detail=None):
    """
    Timer/GO wali jagah ka haal: ('go' | 'timer' | 'empty', text)
    Pehle slot_state() — wahi digit (9,8,7..) aur "GO" me farq karta hai.
    Blob na mile to crop ka OCR (chhota, tez).
    """
    arr = _as_arr(frame_rgb)
    H, W = arr.shape[:2]
    h = max(20, strip[3] - strip[1])
    # GO/countdown strip ke bilkul right me hota hai — chhota area lo,
    # warna page ka doosra text bhi OCR me aa jata hai
    x0 = max(0, strip[2] - 2)
    y0 = max(0, strip[1] - int(0.15 * h)); y1 = min(H, strip[3] + int(0.15 * h))
    if y1 - y0 < 10:
        return 'empty', ''

    # 2 pass (dono 2.4h — chhota window "Go" ke 'o' ko kaat deta tha:
    # 'G' akela digit jaisa lagta hai -> click hi nahi hota tha):
    #   1) ink  -> kisi bhi color ka ink; sirf paas wala cluster ginta hai,
    #              border lines filter (logo/banner door hota hai)
    #   2) blue -> fallback, agar ink mask fail ho (rangeen background)
    for _span, _mode in ((2.4, 'ink'), (2.4, 'blue')):
        x1 = min(W, strip[2] + int(_span * h))
        if x1 - x0 < 10:
            continue
        _key = (x0, y0, x1, y1, _mode)
        _c = _SLOT_CACHE.setdefault(_key, {})
        if detail is not None:
            detail['slot'] = (x0, y0, x1, y1)
            detail['mode'] = _mode
        try:
            st, _txt = slot_state(arr, (x0, y0, x1, y1), _c, detail=detail,
                                  mode=_mode)
            if st in ('go', 'timer'):
                return st, _txt
        except Exception:
            pass

    if not allow_ocr:
        return 'empty', ''

    # OCR sirf tab jab blob na mile (slow)
    crop = Image.fromarray(arr[y0:y1, x0:x1])
    fn = detect_fn or ocr_words
    for kw in ({'upscale': 2, 'psm': 11},):
        try:
            words = fn(crop, **kw)
        except TypeError:
            words = fn(crop)
        except Exception:
            words = []
        for w in words:
            t = _clean(w['text'])
            if t in ('go', 'g0') or (t.startswith('go') and len(t) <= 3):
                return 'go', t
            if t and re.fullmatch(r'[0-9]{1,3}', t):
                return 'timer', t
    return 'empty', ''


def go_visible(frame_rgb, strip, detect_fn=None, allow_ocr=True):
    """Backward-compatible: sirf 'Go' dikh raha hai ya nahi."""
    return go_state(frame_rgb, strip, detect_fn, allow_ocr)[0] == 'go'


def _blue_go_like(sub, h):
    """Blue 'Go'-jaisa text/button hai? 'G' aur 'o' alag hote hain -> pehle jodo."""
    if sub is None or sub.size == 0:
        return False
    a = sub.astype(np.int16)
    blue = ((a[:, :, 2] - a[:, :, 0] > 60) & (a[:, :, 2] - a[:, :, 1] > 40))
    if not blue.any():
        return False
    mask = blue.astype(np.uint8) * 255
    kx = max(3, int(0.35 * h))          # letters ke beech ka gap bhar do
    merged = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, (kx, 3)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(merged)
    for i in range(1, n):
        if (st[i, cv2.CC_STAT_HEIGHT] >= 0.25 * h
                and st[i, cv2.CC_STAT_AREA] >= 0.015 * h * h
                and st[i, cv2.CC_STAT_WIDTH] >= 0.15 * h):
            return True
    return False


def _go_blob_cell(arr, cells, target_idx):
    """OCR 'Go' na mile to: right side ka kaun sa cell blue 'Go' jaisa hai."""
    if not cells:
        return None
    h = max(20, cells[0][3] - cells[0][1])
    for i in range(target_idx + 1, len(cells)):
        c = cells[i]
        if _blue_go_like(arr[c[1]:c[3], c[0]:c[2]], h):
            return i
    return None


# ==================== CLICK ====================
def click_xy(screen, px, py, clicks=None):
    """Seedha point par click (cell ke bahar se) — blind click ke liye."""
    lx, ly = screen.to_logical(px, py)
    lim_w = getattr(screen, 'logi_w', 0) or getattr(screen, 'shot_w', 0)
    lim_h = getattr(screen, 'logi_h', 0) or getattr(screen, 'shot_h', 0)
    if lx < 0 or ly < 0 or (lim_w and lx >= lim_w) or (lim_h and ly >= lim_h):
        log(f"{C.RED}❌ click point screen ke bahar ({lx:.0f},{ly:.0f}) — skip{C.RESET}")
        return False
    pyautogui.moveTo(lx, ly, duration=0.0)      # turant (pehle 0.05s)
    time.sleep(CONFIG['click_delay'])
    n = CONFIG.get('clicks', 1) if clicks is None else clicks
    n = max(1, min(3, int(n)))
    for i in range(n):
        pyautogui.mouseDown()
        time.sleep(0.02)                     # pehle 0.05
        pyautogui.mouseUp()
        if i + 1 < n:
            time.sleep(0.05)                 # pehle 0.08
    # mouse sach me wahin gaya? (DPI/scaling galat ho to yahan pakda jayega)
    _off = None
    try:
        _gx, _gy = pyautogui.position()
        _off = max(abs(_gx - lx), abs(_gy - ly))
    except Exception:
        pass
    if _off is not None and _off > 6:
        log(f"{C.YELLOW}⚠️  mouse ({int(lx)},{int(ly)}) par nahi pahuncha "
            f"(off {_off:.0f}px) — display scaling check karo{C.RESET}")
    log(f"{C.GREEN}🖱️  CLICK ({int(lx)}, {int(ly)}){C.RESET}")
    return True


def click_cell(screen, cell, region=None, clicks=None, jitter=0):
    x1, y1, x2, y2 = cell
    if region:
        x1 += region[0]; x2 += region[0]; y1 += region[1]; y2 += region[1]
    px, py = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    if jitter:
        px += jitter
        py += jitter
    lx, ly = screen.to_logical(px, py)
    log(f"   🎯 target: screen ({px:.0f},{py:.0f}) -> click ({lx:.0f},{ly:.0f}) "
        f"[scale {screen.scale:.2f}x]")

    # screen ke bahar? (galat mapping pakadne ke liye)
    lim_w = getattr(screen, 'logi_w', 0) or getattr(screen, 'shot_w', 0)
    lim_h = getattr(screen, 'logi_h', 0) or getattr(screen, 'shot_h', 0)
    if lx < 0 or ly < 0 or (lim_w and lx >= lim_w) or (lim_h and ly >= lim_h):
        log(f"{C.RED}❌ click point screen ke bahar hai ({lx:.0f},{ly:.0f}) "
            f"— screen {lim_w}x{lim_h}. Click skip.{C.RESET}")
        return False

    ok = click_xy(screen, px, py, clicks)
    # moveTo ne kaam kiya? (DPI galat ho to yahan pakda jayega)
    try:
        got = pyautogui.position()
        if abs(got[0] - lx) > 8 or abs(got[1] - ly) > 8:
            log(f"{C.YELLOW}⚠️  mouse ({got[0]},{got[1]}) par pahuncha, "
                f"expected ({int(lx)},{int(ly)}) — display scaling issue{C.RESET}")
    except Exception:
        pass
    return ok


def calibrate(screen):
    """Screenshot <-> click mapping verify karo (kuch click nahi hota)."""
    print("\n🔧 CALIBRATION — mapping check (koi click nahi hoga)\n")
    try:
        sw, sh = pyautogui.size()
        shot = pyautogui.screenshot()
        print(f"  DPI mode          : {screen.dpi_mode}")
        print(f"  pyautogui.size()  : {sw} x {sh}")
        print(f"  screenshot        : {shot.size[0]} x {shot.size[1]}")
        print(f"  scale (shot/size) : {shot.size[0] / float(sw):.3f}")
        print(f"  active scale      : {screen.scale:.2f}x")
        start = pyautogui.position()
        print(f"  mouse start       : {start}")
        bad = 0
        for tx, ty in [(sw // 4, sh // 4), (sw // 2, sh // 2), (3 * sw // 4, 3 * sh // 4)]:
            pyautogui.moveTo(tx, ty)
            time.sleep(0.15)
            gx, gy = pyautogui.position()
            ok = abs(gx - tx) <= 3 and abs(gy - ty) <= 3
            bad += 0 if ok else 1
            print(f"  moveTo({tx},{ty}) -> ({gx},{gy})  {'OK' if ok else 'MISMATCH'}")
        pyautogui.moveTo(start[0], start[1])
        print("-" * 52)
        if bad == 0 and screen.scale == 1.0:
            print("  ✅ Mapping sahi lagti hai (scale 1.0, moves exact)")
        else:
            print(f"  ⚠️  {bad} move mismatch / scale {screen.scale:.2f} — yehi wajah ho sakti hai")
        _log_write(f"CALIBRATE: dpi={screen.dpi_mode} size={sw}x{sh} shot={shot.size} "
                   f"scale={screen.scale} mismatches={bad}")
    except Exception as e:
        print(f"  ❌ calibration fail: {e}")


def click_test(screen):
    """Clicks kaam kar rahe hain ya nahi — safe test (kahin random click nahi)."""
    print("\n🖱️  CLICK TEST")
    print("   Cursor abhi jahan hai wahin click hoga (3 second me).")
    print("   Pehle Notepad khol lo to best rahega.\n")
    for i in (3, 2, 1):
        print(f"   {i}...", flush=True)
        time.sleep(1.0)

    start = pyautogui.position()
    sw, sh = pyautogui.size()
    pyautogui.moveTo(sw // 2, sh // 2, duration=0.3)
    time.sleep(0.15)
    mid = pyautogui.position()
    pyautogui.moveTo(start[0], start[1], duration=0.3)
    time.sleep(0.15)
    back = pyautogui.position()

    log(f"screen  : logical {sw}x{sh}")
    log(f"start   : {start}")
    log(f"center  : moved to ({sw // 2}, {sh // 2}) -> actual {mid}")
    log(f"back    : returned -> actual {back}")
    ok_move = abs(mid[0] - sw // 2) <= 8 and abs(mid[1] - sh // 2) <= 8
    log(f"moveTo  : {'✅ sahi' if ok_move else '❌ galat (display scaling issue)'}")

    pyautogui.click()
    log(f"{C.GREEN}🖱️  click bheja {back} par{C.RESET}")
    log("Agar Notepad me cursor/text hila to clicks kaam kar rahe hain ✅")


# ==================== REGION PICKER ====================
def pick_point(label):
    print(f"\n{label}")
    print("   Mouse sahi jagah le jao, phir ENTER dabao")
    stop = threading.Event()

    def show():
        while not stop.is_set():
            x, y = pyautogui.position()
            sys.stdout.write(f"\r   📍 ({x}, {y})        ")
            sys.stdout.flush()
            time.sleep(0.08)
    t = threading.Thread(target=show, daemon=True)
    t.start()
    try:
        input()
    except KeyboardInterrupt:
        stop.set(); print(); sys.exit(0)
    stop.set(); t.join(timeout=0.3)
    x, y = pyautogui.position()
    print(f"\r   ✅ ({x}, {y})")
    return x, y


def pick_region():
    x1, y1 = pick_point("👉 Step 1: CAPTCHA ke TOP-LEFT corner par mouse le jao")
    x2, y2 = pick_point("👉 Step 2: BOTTOM-RIGHT corner par")
    x, y = min(x1, x2), min(y1, y2)
    w, h = abs(x2 - x1), abs(y2 - y1)
    if w < 50 or h < 40:
        print(f"{C.RED}❌ Region bahut chhota{W}{C.RESET}")
        sys.exit(1)
    with open(REGION_FILE, 'w') as f:
        f.write(f"{x},{y},{w},{h},#dpi")     # marker: coords DPI-aware hain
    return (x, y, w, h)


def load_region():
    if os.path.exists(REGION_FILE):
        try:
            with open(REGION_FILE) as f:
                toks = [t.strip() for t in f.read().strip().split(',')]
            nums = [int(t) for t in toks[:4]]
            marked = len(toks) > 4 and toks[4].startswith('#dpi')
            if not marked:
                # purana region (DPI-aware hone se pehle ka) -> bharosa nahi
                log(f"{C.YELLOW}⚠️  Purana region.txt mila — DPI mode badal gaya hai, "
                    f"ignore kar raha hoon. '--manual' se dobara select karo.{C.RESET}")
                return None
            return tuple(nums)
        except Exception:
            pass
    return None


def parse_region(s):
    try:
        p = [int(v) for v in s.split(',')]
        if len(p) != 4:
            raise ValueError
        return tuple(p)
    except ValueError:
        print(f"{C.RED}❌ Region format: x,y,w,h{C.RESET}")
        sys.exit(1)


# ==================== MODES ====================
def solve_now(screen, region, once=True, dry_run=False, debug=False):
    frame = screen.grab()
    res = analyse(frame, region=region)
    st = res['status']
    if st == 'no_click':
        log(f"{C.RED}❌ 'Click' nahi mila — CAPTCHA screen par khula hai?{C.RESET}")
        return False
    if st == 'no_strip':
        log(f"{C.RED}❌ Strip/boxes detect na hue{C.CYAN} → --manual se region select karo{C.RESET}")
        if STRIP_FAIL:
            log(f"   reason: {STRIP_FAIL}")
        if debug:
            log('   debug: ' + str(save_debug(frame, res, 'nostrip')))
        return False
    if st in ('no_boxes', 'no_target'):
        log(f"{C.RED}❌ {st}{C.RESET}")
        if debug:
            log('   debug: ' + str(save_debug(frame, res, st)))
        return False

    print_scores(res)
    if debug:
        log('   debug: ' + str(save_debug(frame, res, 'ok')))
    if st == 'wait_go':
        log(f"{C.YELLOW}⏳ 'Go' ka intezaar...{C.RESET}")
        return False
    pick_idx, reason, best_score = choose_box(res)
    if pick_idx is None or pick_idx == res.get('target_idx'):
        log(f"{C.RED}❌ koi box choose nahi hua{C.RESET}")
        return False
    # 🛡️ clue cell par click kabhi nahi
    if cell_has_word(res['cells'][pick_idx], res.get('click')):
        log(f"{C.RED}❌ chuna hua cell clue cell hai — click skip{C.RESET}")
        return False
    box_no = res['box_idx'].index(pick_idx) + 1
    tag = 'match' if reason == 'match' else 'RANDOM — clue match nahi mila'
    if dry_run:
        log(f"{C.CYAN}🧪 dry-run: Box{box_no} [{tag}] ({best_score:.2f}) — click nahi kiya{C.RESET}")
        return True
    log(f"→ Box{box_no} [{tag}] (score {best_score:.2f})")
    click_cell(screen, res['cells'][pick_idx], region, CONFIG['clicks'])
    return True


BAD_STATES = ('no_click', 'no_strip', 'no_boxes', 'no_target')
STATE_HINT = {
    'no_click': " — CAPTCHA screen par lao (browser aage rakho)",
    'no_strip': " — boxes detect na hue; --manual se region select karo",
    'no_boxes': " — boxes na mile",
    'no_target': " — target shape na mila",
}


CACHE_VERSION = 2      # v2 = naya 4-cell layout; purana cache auto-ignore


def load_layout_cache(screen=None):
    """Pichli baar ka layout — isse start hote hi kaam shuru (full OCR nahi)."""
    try:
        with open(LAYOUT_CACHE) as f:
            d = json.load(f)
        if d.get('v') != CACHE_VERSION:
            return None       # purane layout ka cache (5-cell) -> phek do
        click = d.get('click')
        if not isinstance(click, dict):
            return None
        ts = d.get('ts', 0)
        if time.time() - ts > 900:      # 15 min purana -> bharosa nahi
            return None
        if screen is not None and d.get('size'):
            sw, sh = d['size']
            if abs(sw - screen.shot_w) > 4 or abs(sh - screen.shot_h) > 4:
                return None       # resolution badal gaya -> cache bekaar
        return {'click': click, 'box_rel': d.get('box_rel')}
    except Exception:
        return None


def save_layout_cache(layout, screen=None):
    try:
        d = {'v': CACHE_VERSION, 'click': layout['click'],
             'box_rel': layout.get('box_rel'),
             'ts': time.time(), 'saved': time.strftime('%Y-%m-%d %H:%M:%S')}
        if screen is not None:
            d['size'] = [screen.shot_w, screen.shot_h]
        with open(LAYOUT_CACHE, 'w') as f:
            json.dump(d, f)
    except Exception:
        pass



# ==================== MULTI CAPTCHA (5-6 browser ek saath) ====================
_SCAN_CHUNK = 8        # ek scan me itne candidates (baaki agle scan me)
_SCAN_I = [0]          # rotating index
_FULL_SCAN_AT = [0.0]  # aakhri poora (dheema) scan kab hua


def _label_rank(w):
    """Asli 'Click' label bada hota hai; page ke chhote laal decoration se alag."""
    if not w:
        return (0, 0)
    return (1 if w.get('h', 0) >= 14 else 0, float(w.get('w', 0) * w.get('h', 0)))


def _overlap(a, b):
    """Do boxes kitna overlap karte hain (0..1)."""
    x1 = max(a[0], b[0]); y1 = max(a[1], b[1])
    x2 = min(a[2], b[2]); y2 = min(a[3], b[3])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    return inter / float(area_a)


def find_captchas(gray, arr, words):
    """
    Screen par SAARE CAPTCHA dhoondho (5-6 browser windows ho sakti hain).
    Har candidate ko score milta hai — "jyada sahi" wala upar.
    Return: [{'click','cells','strip','target_idx','score'}] (score se sorted)
    """
    H, W = gray.shape[:2]
    words = list(words or [])
    cands = [w for w in words if 'click' in _clean(w['text']) and w['h'] >= 6]
    weak = []                       # sosha laal words (page text) — last resort
    if not cands:
        # OCR ne 'Click' miss kiya -> laal label geometry se dhoondho
        reds = _red_click_words(arr)
        if reds:
            words = words + reds
            cands = [w for w in reds if w.get('solo', True)]
            weak = [w for w in reds if not w.get('solo', True)]
    if not cands:
        return []

    gos = [w for w in words
           if _clean(w['text']) in ('go', 'g0')
           or (_clean(w['text']).startswith('go') and len(_clean(w['text'])) <= 3)]

    def _band_score(w):
        """CAPTCHA band ka background pale hota hai — isse sasta hint milta hai."""
        try:
            h_, w_ = max(1.0, w['h']), max(1.0, w['w'])
            x0 = int(max(0, w['x'] - 1.5 * w_)); x1 = int(min(W, w['x'] + 2.5 * w_))
            y0 = int(max(0, w['y'] - 1.0 * h_)); y1 = int(min(H, w['y'] + 5.0 * h_))
            sub = arr[y0:y1, x0:x1].astype(np.int16)
            r_, g_, b_ = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
            pale = float((((r_ > 228) & (g_ > 222) & (b_ < 232))).mean())
        except Exception:
            pale = 0.0
        return pale + (0.5 if w['h'] >= 14 else 0.0)

    def _scan(cand_list, budget=None, fast=False):
        t_end = None if budget is None else time.time() + budget
        out = []
        for c in cand_list:
            # asli CAPTCHA 2ms me mil jata hai; page text 120ms khaata hai ->
            # budget ke baad ruk jao warna GO late pad jata hai
            if t_end is not None and time.time() > t_end:
                break
            cells, strip = detect_strip(gray, c, arr=arr, fast=fast)
            if not cells or not (2 <= len(cells) <= 8):
                continue
            ti = next((i for i, cc in enumerate(cells) if cell_has_word(cc, c)), None)
            if ti is None:
                continue
            # duplicate strip (ek hi CAPTCHA ke 2 laal words): chhota decoration nahi,
            # BADA word asli 'Click' label hota hai — usi ko rakho. (Warna clue cell
            # galat cell maan liya jata tha aur us par click chala jata tha.)
            dup = next((o for o in out if _overlap(strip, o['strip']) > 0.55), None)
            if dup is not None:
                if _label_rank(c) <= _label_rank(dup['click']):
                    continue
                out.remove(dup)
            # asli CAPTCHA strip itni chhoti nahi hoti (page text se bane
            # "CAPTCHA" yahin ruk jate hain -> random jagah click nahi)
            if (strip[3] - strip[1]) < 30 or (strip[2] - strip[0]) < 120:
                continue

            # ⚠️ FALSE TRACKER GUARD (user ke log me slot 'InPrivate' padh raha tha):
            # bogus strip aksar browser chrome / page area par banti hai. Asli CAPTCHA
            # me strip ki height 'Click' label ke ~2.5-9 guna hoti hai.
            _sh = float(strip[3] - strip[1])
            _lh = max(9.0, float(c['h']))
            if not (1.8 <= _sh / _lh <= 12.0):
                continue
            # clue cell me asli glyph (bold ink) hona chahiye — khali/UI cell reject
            if arr is not None:
                try:
                    _tc = cells[ti]
                    if (_tc[3] - _tc[1]) >= 12 and (_tc[2] - _tc[0]) >= 12:
                        _tcrop = arr[_tc[1]:_tc[3], _tc[0]:_tc[2]]
                        _blank = [(c['x'] - _tc[0] - 4, c['y'] - _tc[1] - 4,
                                   c['x'] + c['w'] - _tc[0] + 4,
                                   c['y'] + c['h'] - _tc[1] + 4)]
                        if glyph_extract(_tcrop, blank_boxes=_blank) is None:
                            continue
                except Exception:
                    pass

            # ---- score: kaunsa CAPTCHA sabse "pakka" lagta hai ----
            score = 0
            n = len(cells)
            if n == 4:
                score += 3               # naya layout (3 box + clue)
            elif 3 <= n <= 7:
                score += 2
            if ti == n - 1:
                score += 1               # clue cell aakhri me
            if any(cell_has_word(cc, g) for cc in cells for g in gos):
                score += 3               # paas me 'Go' word
            h = max(1, strip[3] - strip[1])
            w = max(1, strip[2] - strip[0])
            if 2.0 <= w / float(h) <= 8.0:
                score += 1               # CAPTCHA jaisa aspect
            # slot me timer/GO dikh raha hai? (sabse strong signal)
            try:
                st, _ = go_state(arr, (strip[2], strip[1], strip[2], strip[3]),
                                 allow_ocr=False)
                if st in ('go', 'timer'):
                    score += 3
            except Exception:
                pass
            out.append({'click': c, 'cells': cells, 'strip': strip,
                        'target_idx': ti, 'score': score})
        return out

    try:
        cands = sorted(cands, key=lambda w: -_band_score(w))
    except Exception:
        pass

    # ek call me saare candidates scan karna mehnga hai (page ke text par 120-350 ms
    # barbaad hote hain) -> CHUNK me scan karo, har call thodi der me aage badhti hai
    n_all = len(cands)
    if n_all <= _SCAN_CHUNK:
        # chhota screen: pehle fast + budget, kuch na mile to (10s me ek baar) poora scan
        out = _scan(cands, budget=0.40, fast=True)
        if not out and (time.time() - _FULL_SCAN_AT[0]) > 10.0:
            _FULL_SCAN_AT[0] = time.time()
            out = _scan(cands, budget=None, fast=False)
    else:
        # bada screen: har call me agle _SCAN_CHUNK candidates (rotating), fast mode.
        # Isse ek call kabhi lambi nahi hoti (GO late nahi padta) aur kuch hi call me
        # poora screen cover ho jata hai.
        i0 = _SCAN_I[0] % n_all
        _SCAN_I[0] = (i0 + _SCAN_CHUNK) % n_all
        out = _scan(cands[i0:] + cands[:i0], budget=0.30, fast=True)
    if not out and weak:
        # laal page-text se bhi kuch na bana -> ab soshe candidates try karo
        out = _scan(weak, budget=0.25)
    out.sort(key=lambda d: -d['score'])
    # kamzor candidates (ad/banner jaisa) hata do — "wrong captcha" click na ho
    strong = [d for d in out if d['score'] >= 3]
    return (strong or out)[:CONFIG['max_captchas']]


def _target_region(tr, frame_size):
    """
    Tracker ke liye crop region (strip + slot area) — (x, y, w, h) me.
    ⚠️ Pehle yahan (x1, y1, x2, y2) laut raha tha aur caller use (x,y,w,h)
    samajhta tha -> crop bahut bada ho jata tha (slow + page ka junk andar).
    """
    W, H = frame_size
    x1, y1, x2, y2 = tr['strip']
    h = max(10, y2 - y1)
    pad = max(4, int(0.05 * h))
    rx = max(0, int(x1) - pad)
    ry = max(0, int(y1) - pad)
    rw = min(W - rx, int(x2 + 2.6 * h) - rx)
    rh = min(H - ry, int(y2 + pad) - ry)
    return (rx, ry, max(12, rw), max(12, rh))


def run_multi(screen, region=None, dry_run=False, debug=False, go_required=True):
    """
    Ek saath kai CAPTCHA (5-6 browser) — har ek ka apna timer/GO.
    Jis CAPTCHA ka 'GO' aaya, usi par turant click.
    """
    mode = 'region' if region else 'full-screen (multi CAPTCHA)'
    print(f"{C.BLUE}{C.BOLD}👀 Monitor ON ({mode}) — har CAPTCHA ka apna GO{C.RESET}")
    print("   Stop: Ctrl+C  ya  mouse corner par\n")

    trackers = []          # har CAPTCHA ka state
    words = None
    last_detect = 0.0
    last_dump = 0.0        # debug screenshot (ek hi baar) ke liye
    last_click = 0.0
    blind_count = 0
    last_none = time.time()
    last_known_pt = None       # aakhri asli CAPTCHA ka click point

    def log_t(i, msg):
        log(f"{C.MAGENTA}[#{i + 1}]{C.RESET} {msg}")

    while True:
        try:
            frame = screen.grab()
            arr = np.array(frame)
            gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
            now = time.time()

            # ---- naye CAPTCHA dhoondho (OCR sirf zaroorat par) ----
            _gap = 0.8 if not trackers else (3.0 if len(trackers) < 3 else 8.0)
            if (words is None or (now - last_detect) > _gap):
                words = locate_words(frame)
                found = find_captchas(gray, arr, words)
                last_detect = now
                _before = len(trackers)
                for f in found:
                    key = (f['strip'][0] // 24, f['strip'][1] // 24)
                    if any(abs(t['strip'][0] - f['strip'][0]) < 24
                           and abs(t['strip'][1] - f['strip'][1]) < 24 for t in trackers):
                        continue
                    trackers.append({'click': f['click'], 'strip': f['strip'],
                                     'last_click': 0.0, 'attempts': 0,
                                     'clicked_fp': None, 'fails': 0})
                    # blind click ke liye yaad rakho ki asli CAPTCHA kahan tha
                    _cs = f.get('cells') or []
                    if _cs:
                        _c0 = _cs[0]
                        last_known_pt = ((_c0[0] + _c0[2]) / 2.0,
                                         (_c0[1] + _c0[3]) / 2.0)
                if found and len(trackers) > _before:
                    log(f"{C.GREEN}✅ {len(found)} CAPTCHA mile — "
                        f"{len(trackers)} track par hain{C.RESET}")
                elif not found and not trackers and (now - last_dump) > 20.0:
                    last_dump = now
                    words = words or []
                    nclick = sum(1 for w in words if 'click' in _clean(w['text']))
                    reds = _red_click_words(arr)
                    p = save_dump(arr, words + reds, [], tag='fail')
                    log(f"{C.YELLOW}🔎 CAPTCHA nahi mila — OCR ne {len(words)} words "
                        f"dekhe, 'Click' {nclick}, laal-label {len(reds)}"
                        + (f" → screenshot: {p}" if p else "") + C.RESET)

            # ---- har CAPTCHA ko check karo (10 browser = sasta rakhna zaroori) ----
            alive = []
            for i, tr in enumerate(trackers):
                reg = _target_region(tr, (gray.shape[1], gray.shape[0]))
                cw_local = dict(tr['click'])
                cw_local['x'] -= reg[0]; cw_local['y'] -= reg[1]

                # ⚡ 1) SIRF slot dekho (~2ms) — timer chalta rehta hai
                _dbg = {}
                st, _txt = go_state(arr, (tr['strip'][2], tr['strip'][1],
                                          tr['strip'][2], tr['strip'][3]),
                                    detail=_dbg)
                # ⚠️ slot me page/browser ka text (jaise 'inprivate', 'earned') aaye to
                # ye asli CAPTCHA nahi hai — us tracker ko hata do (warna GO kabhi nahi
                # dikhega aur galat jagah click ka risk rehta hai)
                _bad = ''
                for _w in (_txt or '').split():
                    _w = _clean(_w)
                    if len(_w) >= 4 and _w.isalpha() and not _w.startswith('go'):
                        _bad = _w
                        break
                if _bad and st != 'go':
                    tr['fails'] = tr.get('fails', 0) + 1
                    if tr['fails'] <= 2:
                        log_t(i, f"{C.YELLOW}⚠️ slot me page ka text '{_bad}' — "
                                 f"CAPTCHA nahi lagta, tracker hata rahe hain{C.RESET}")
                        alive.append(tr)
                    else:
                        log_t(i, f"{C.YELLOW}🗑️ false CAPTCHA list se hata diya{C.RESET}")
                    continue
                if st != 'go':
                    _key = (st, _dbg.get('blobs'), _dbg.get('size'),
                            _dbg.get('holes'), _txt)
                    if _key != tr.get('slot_key'):
                        tr['slot_key'] = _key
                        _info = (f"blobs={_dbg.get('blobs')} {_dbg.get('size')} "
                                 f"holes={_dbg.get('holes')} '{_txt}'")
                        log_t(i, f"{C.YELLOW}⏳ slot {st}: {_info}{C.RESET}")
                        _sl = _dbg.get('slot')
                        if _sl:
                            try:
                                Image.fromarray(arr[_sl[1]:_sl[3],
                                                    _sl[0]:_sl[2]]).save(
                                    'clicker_slot_last.png')
                            except Exception:
                                pass
                    # 🔥 PRE-COMPUTE: timer chalte waqt hi answer nikal lo, taaki GO
                    # dikhne par sirf click karna pade (analyse 12ms + sab kuch
                    # pehle se ready). Har 0.8s me refresh.
                    if (now - tr.get('pre_ts', 0.0)) > 0.8:
                        tr['pre_ts'] = now
                        try:
                            _r = analyse(arr, region=reg, click_word=cw_local,
                                         check_go=False, go_required=False)
                            if _r.get('status') == 'ok':
                                _p, _why, _sc = choose_box(_r)
                                if (_p is not None
                                        and not cell_has_word(_r['cells'][_p],
                                                              _r.get('click'))):
                                    _c = _r['cells'][_p]
                                    tr['pre'] = {
                                        'x': (_c[0] + _c[2]) / 2.0 + reg[0],
                                        'y': (_c[1] + _c[3]) / 2.0 + reg[1],
                                        'why': _why, 'sc': _sc,
                                        'fp': _r.get('fp')}
                                else:
                                    tr['pre'] = None
                        except Exception:
                            pass
                    alive.append(tr)
                    continue

                # ⚡ 2) GO aa gaya
                _pre = tr.get('pre')
                if _pre and (now - tr.get('pre_ts', 0.0)) < 2.0:
                    # answer pehle se taiyar hai -> seedha click (analyse skip)
                    if (now - tr.get('last_click', 0.0)) < 3.0:
                        alive.append(tr)
                        continue          # abhi isi CAPTCHA par click hua hai
                    if tr.get('clicked_fp') is not None and _pre.get('fp') is not None \
                            and fp_diff(tr['clicked_fp'], _pre['fp']) < 4.0:
                        alive.append(tr)
                        continue          # ye CAPTCHA already click ho chuka
                    log_t(i, f"{C.GREEN}🟢 GO → [{_pre['why']}] {_pre['sc']:.2f} "
                             f"(ready){C.RESET}")
                    if not dry_run:
                        click_xy(screen, _pre['x'], _pre['y'])
                    tr['last_click'] = last_click = now
                    tr['clicked_fp'] = _pre.get('fp')
                    tr['attempts'] = tr.get('attempts', 0) + 1
                    tr['pre'] = None
                    blind_count = 0
                    last_none = now
                    alive.append(tr)
                    continue

                res = analyse(arr, region=reg, click_word=cw_local,
                              check_go=False, go_required=False)
                if res['status'] in BAD_STATES:
                    tr['fails'] += 1
                    if tr['fails'] <= 3:
                        alive.append(tr)
                    else:
                        log_t(i, f"{C.YELLOW}CAPTCHA gayab — list se hata diya{C.RESET}")
                    continue
                tr['fails'] = 0
                tr['strip'] = (res['strip'][0] + reg[0], res['strip'][1] + reg[1],
                               res['strip'][2] + reg[0], res['strip'][3] + reg[1])
                tr['cells'] = res['cells']; tr['reg'] = reg
                alive.append(tr)

                # click register hua? — wahi CAPTCHA rehta hai to dobara click nahi
                if tr['clicked_fp'] is not None:
                    # ⚠️ pehle TIME lock: detection me 1-2 px jitter se fingerprint
                    # badal jata tha aur tool use "naya CAPTCHA" samajh ke dobara
                    # click kar deta tha. 3s tak usi CAPTCHA par dubara click nahi.
                    if (now - tr['last_click']) < 3.0:
                        continue
                    if fp_diff(tr['clicked_fp'], res.get('fp')) > 4.0:
                        tr['clicked_fp'] = None     # naya CAPTCHA aa gaya
                        tr['attempts'] = 0
                    elif tr['attempts'] >= 2:
                        continue                    # 2 try ho gaye — chup raho

                if res['status'] != 'ok':
                    alive.append(tr)
                    continue

                # ---- 'GO' aa gaya -> usi time click ----
                if tr['clicked_fp'] is not None and fp_diff(tr['clicked_fp'], res.get('fp')) < 4.0:
                    continue        # ye CAPTCHA already click ho chuka hai
                pick, reason, sc = choose_box(res)
                if pick is None or pick == res.get('target_idx'):
                    continue
                # 🛡️ clue cell par click KABHI nahi (layout galat detect hua ho to bhi):
                # jis cell me laal 'Click' label hai, wo answer-box nahi ho sakta.
                if cell_has_word(res['cells'][pick], res.get('click')):
                    log_t(i, f"{C.YELLOW}⚠️ chuna hua cell clue cell hai — click skip"
                             f"{C.RESET}")
                    continue
                box_no = res['box_idx'].index(pick) + 1
                tag = 'match' if reason == 'match' else 'RANDOM'
                _sc_all = ' '.join(f"{x:.2f}" for x in (res.get('scores') or []))
                log_t(i, f"{C.GREEN}🟢 GO → Box{box_no} [{tag}] {sc:.2f}"
                        f"{'' if tag == 'match' else f'  scores: {_sc_all}'}{C.RESET}")
                if dry_run:
                    log_t(i, f"{C.CYAN}🧪 dry-run: click nahi{C.RESET}")
                else:
                    click_cell(screen, res['cells'][pick], region=reg, clicks=CONFIG['clicks'])
                    _c = res['cells'][pick]
                    last_known_pt = ((_c[0] + _c[2]) / 2.0 + reg[0],
                                     (_c[1] + _c[3]) / 2.0 + reg[1])
                tr['last_click'] = last_click = now
                tr['clicked_fp'] = res.get('fp')
                tr['attempts'] = tr.get('attempts', 0) + 1
                blind_count = 0
                last_none = now
            trackers = alive

            # ---- kuch bhi nahi mila -> blind click (sirf PEHLE SE JAANI jagah) ----
            # ⚠️ screen ke beech me click karna = random jagah click (user ki shikayat).
            # Isliye blind click sirf wahan jata hai jahan pehle asli CAPTCHA tha.
            if not trackers:
                if (now - last_none) > 4.0 and (now - last_click) > 4.0 and blind_count < 5:
                    if CONFIG['blind_click'] and not dry_run:
                        pt = last_known_pt
                        if pt is not None:
                            blind_count += 1
                            log(f"{C.YELLOW}🕳️  CAPTCHA nahi mila — pichhli CAPTCHA "
                                f"jagah click ({blind_count}/5): "
                                f"({pt[0]:.0f},{pt[1]:.0f}){C.RESET}")
                            click_xy(screen, pt[0], pt[1])
                            last_click = time.time()
                elif blind_count >= 5 and (now - last_click) > 10:
                    log(f"{C.RED}🛑 blind clicking band — `--manual` se region do{C.RESET}")
                    blind_count = 6

            time.sleep(min(CONFIG['scan_interval'], 0.04))
        except pyautogui.FailSafeException:
            raise
        except KeyboardInterrupt:
            raise
        except Exception as e:
            log(f"⚠️ error: {e}")
            time.sleep(0.4)


def run_auto(screen, region, dry_run=False, debug=False, go_required=True):
    mode = 'region' if region else 'full-screen auto-detect'
    print(f"{C.BLUE}{C.BOLD}👀 Monitor ON ({mode}) — 'GO' dikhte hi click{C.RESET}")
    print("   Stop: Ctrl+C  ya  mouse corner par\n")

    layout = None
    if region is None:
        cached = load_layout_cache(screen)
        if cached:
            layout = cached
            log(f"{C.CYAN}⚡ Saved layout se start (fast) — full OCR skip{C.RESET}")

    last_state = ''
    last_click = 0.0
    wait_since = time.time()
    stable_cell, stable_count = None, 0
    last_nogo_log = 0.0
    last_slot_txt = ''
    _last_slot_key = None
    bad_streak = 0
    last_seen_layout = time.time() if layout else 0.0
    last_click_pt = None        # aakhri click kahan hua (blind click ke liye)
    known_pt = None             # last known CAPTCHA area (blind click ke liye)
    if layout and layout.get('click'):
        _c = layout['click']
        known_pt = (_c['x'] + _c['w'] / 2.0, _c['y'] + _c['h'] / 2.0)
    state_since = time.time()   # ye status kab se chal raha hai
    last_status = ''            # pichla status (transition detect ke liye)

    def blind_due(since):
        """CAPTCHA detect nahi ho raha — seedha click karna chahiye?"""
        if not CONFIG['blind_click'] or dry_run:
            return False
        if (time.time() - since) < CONFIG['blind_after']:
            return False
        if (time.time() - last_click) < CONFIG['blind_cooldown']:
            return False
        # page transition me na click karein (click/detection ke turant baad)
        if (time.time() - max(last_seen_layout, last_click)) < CONFIG['blind_gap']:
            return False
        # pehle kabhi CAPTCHA mila ho (warna kisi bhi page par random click!)
        return (time.time() - last_seen_layout) < 300

    blind_count = 0             # lagataar blind clicks (safety limit)

    def do_blind_click():
        nonlocal last_click, last_click_pt, blind_count
        if blind_count >= 5:
            if blind_count == 5:
                log(f"{C.RED}🛑 5 blind clicks ho gaye, CAPTCHA phir bhi nahi mila — "
                    f"blind clicking band. `--manual` se region do.{C.RESET}")
                blind_count = 6
            return
        blind_count += 1
        pt = last_click_pt or known_pt
        if pt is None and layout and layout.get('click'):
            c = layout['click']
            pt = (c['x'] + c['w'] / 2.0, c['y'] + c['h'] / 2.0)
        if pt is None:
            pt = ((getattr(screen, 'shot_w', 0) or 1920) / 2.0,
                  (getattr(screen, 'shot_h', 0) or 1080) / 2.0)
        log(f"{C.YELLOW}🕳️  CAPTCHA detect nahi hua — seedha click (GO ka intezaar nahi): "
            f"({pt[0]:.0f},{pt[1]:.0f}){C.RESET}")
        click_xy(screen, pt[0], pt[1])
        last_click = time.time()
        last_click_pt = pt
    seen_sig = None         # is CAPTCHA ka target shape (wait timer reset ke liye)
    strip_since = 0.0       # CAPTCHA pehli baar kab dikha
    pending_fp = None       # click ke baad poore CAPTCHA ka fingerprint
    pending_sig = None      # click ke baad target shape (verify ke liye)
    pending_local = -1
    click_attempts = 0

    while True:
        try:
            frame = screen.grab()

            if layout is None:
                # ---- AUTO-DETECT: saare 'Click' candidates me se asli CAPTCHA ----
                res = analyse(frame, region=region, go_required=go_required, check_go=True)
                if res['status'] != last_status:
                    last_status, state_since = res['status'], time.time()
                if res['status'] not in BAD_STATES:
                    last_seen_layout = time.time()
                    blind_count = 0
                    if res.get('cells'):
                        _c = res['cells'][res['target_idx']]
                        known_pt = ((_c[0] + _c[2]) / 2.0 + (region[0] if region else 0),
                                    (_c[1] + _c[3]) / 2.0 + (region[1] if region else 0))
                if res['status'] in BAD_STATES:
                    seen_sig, strip_since = None, 0.0
                    bad_streak += 1
                    if blind_due(state_since):
                        do_blind_click()
                        continue
                    if last_state != res['status']:
                        reason = (f" [{STRIP_FAIL}]"
                                  if res['status'] == 'no_strip' and STRIP_FAIL else '')
                        extra = ''
                        if res.get('n_candidates'):
                            extra = f" ({res['n_candidates']} 'click' words mile, koi strip nahi bani)"
                        log(f"{C.YELLOW}👀 {res['status']}"
                            f"{STATE_HINT.get(res['status'], '')}{reason}{extra}{C.RESET}")
                        last_state = res['status']
                        if debug:
                            log('   debug: ' + str(save_debug(frame, res, res['status'])))
                    bad_streak = 0
                    time.sleep(CONFIG['scan_interval'] if last_state != 'no_click' else 0.7)
                    continue

                layout = {'click': res['click'], 'box_rel': res.get('box_rel')}
                save_layout_cache(layout, screen)
                log(f"{C.GREEN}✅ CAPTCHA mil gaya — {len(res['scores'])} boxes{C.RESET}")
                print_scores(res)
                if debug:
                    log('   debug: ' + str(save_debug(frame, res, 'locate')))
            else:
                # ---- FAST TRACK: cached layout, ~10ms/frame (fast) ----
                # box_rel cache me nahi bhejte — har frame par cells se recompute
                # hota hai, taaki layout badalne par galat cell na chune
                res = analyse(frame, region=region, click_word=layout['click'],
                              check_go=True, go_required=go_required)
                if res['status'] != last_status:
                    last_status, state_since = res['status'], time.time()
                if res['status'] not in BAD_STATES:
                    last_seen_layout = time.time()
                    blind_count = 0
                    if res.get('cells'):
                        _c = res['cells'][res['target_idx']]
                        known_pt = ((_c[0] + _c[2]) / 2.0 + (region[0] if region else 0),
                                    (_c[1] + _c[3]) / 2.0 + (region[1] if region else 0))
                if res['status'] in BAD_STATES:
                    seen_sig, strip_since = None, 0.0
                    bad_streak += 1
                    if blind_due(state_since):
                        do_blind_click()
                        continue
                    if bad_streak >= 3:
                        log(f"{C.CYAN}🔄 Layout nahi mila — dobara auto-detect{C.RESET}")
                        layout = None
                        bad_streak = 0
                    time.sleep(CONFIG['scan_interval'])
                    continue
                bad_streak = 0

            if res['status'] == 'wait_go':
                if last_state != 'wait_go':
                    if CONFIG['go_timeout'] > 0:
                        hint = f"({CONFIG['go_timeout']:.0f}s baad phir bhi click)"
                    else:
                        hint = "(sirf 'GO' dikhne par click hoga)"
                    log(f"{C.YELLOW}⏳ Timer chal raha hai — 'GO' ka intezaar {hint}{C.RESET}")
                    last_state = 'wait_go'
                    wait_since = time.time()
                    last_slot_txt = res.get('slot_text') or ''

                # countdown dikhao: '⏳ timer: 9' (har digit par ek baar)
                _st = res.get('slot_text') or ''
                if _st and _st != last_slot_txt:
                    last_slot_txt = _st
                    log(f"{C.YELLOW}⏳ timer: {_st}{C.RESET} — 'GO' aate hi click")
                _dbg = res.get('slot_debug') or {}
                if _dbg:
                    _key = (_dbg.get('blobs'), _dbg.get('size'),
                            _dbg.get('holes'), _st)
                    if _key != _last_slot_key:
                        _last_slot_key = _key
                        log(f"{C.YELLOW}   slot: blobs={_dbg.get('blobs')} "
                            f"{_dbg.get('size')} holes={_dbg.get('holes')} "
                            f"'{_st}'{C.RESET}")

                waited = time.time() - wait_since
                if (CONFIG['go_timeout'] > 0 and waited > CONFIG['go_timeout']
                        and (time.time() - last_click) > 2.5):
                    _pi, _rs, _sc = choose_box(res)
                    if _pi is None:
                        time.sleep(CONFIG['scan_interval'])
                        continue
                    if (time.time() - last_nogo_log) > 5.0:
                        log(f"{C.YELLOW}⚠️  'GO' nahi mila ({waited:.0f}s) — "
                            f"phir bhi Box{res['box_idx'].index(_pi)+1} par click{C.RESET}")
                        last_nogo_log = time.time()
                    if debug:
                        log('   debug: ' + str(save_debug(frame, res, 'nogo')))
                    if dry_run:
                        log(f"{C.CYAN}🧪 dry-run: click roka gaya{C.RESET}")
                    else:
                        click_cell(screen, res['cells'][_pi], region, CONFIG['clicks'])
                        pending_sig = res.get('target_sig')
                        pending_fp = res.get('fp')
                        pending_local = _pi
                        click_attempts = 1
                        time.sleep(1.2)
                    last_click = time.time()
                    _c = res['cells'][_pi]
                    last_click_pt = ((_c[0] + _c[2]) / 2.0 + (region[0] if region else 0),
                                     (_c[1] + _c[3]) / 2.0 + (region[1] if region else 0))
                    wait_since = time.time()
                    last_state = ''
                # 'GO' ke liye tez polling (sirf blue blob check hota hai)
                time.sleep(min(CONFIG['scan_interval'], 0.1))
                continue

            # ---- click register hua? (poora CAPTCHA wahi hai to retry) ----
            # sirf shape same hone se retry NA karo — do alag CAPTCHA ka shape
            # milta-julta ho sakta hai, aur tab "time ke baad" click hota dikhta tha
            if pending_sig is not None and res.get('target_sig') is not None:
                same = (iou(pending_sig, res['target_sig']) > 0.85
                        and fp_diff(pending_fp, res.get('fp')) < 4.0)
                if same:
                    if click_attempts < 2 and (time.time() - last_click) > 2.0:
                        log(f"{C.YELLOW}⚠️  Click register nahi hua — dobara try "
                            f"({click_attempts}/2){C.RESET}")
                        _pi, _rs, _sc = choose_box(res)
                        if not dry_run and _pi is not None:
                            click_cell(screen, res['cells'][_pi], region,
                                       CONFIG['clicks'], jitter=click_attempts * 7)
                        click_attempts += 1
                        last_click = time.time()
                        time.sleep(1.0)
                        continue
                    if click_attempts >= 2:
                        log(f"{C.RED}❌ baar baar click kiya par CAPTCHA wahi hai — "
                            f"site/coordinates issue. --calibrate chalao.{C.RESET}")
                        pending_sig, click_attempts = None, 0
                else:
                    pending_sig, click_attempts = None, 0

            # ---- naya CAPTCHA? -> 11s wait timer reset ----
            csig = res.get('target_sig')
            # 0.5 threshold: shape me halka noise aaye to wait reset na ho (warna
            # har frame reset hota rahega aur click kabhi nahi hoga)
            if csig is None or seen_sig is None or iou(seen_sig, csig) < 0.5:
                seen_sig = csig
                strip_since = time.time()

            # ---- timer ke dauraan click nahi (GO jaldi/ galat dikh jaye to bhi) ----
            if CONFIG['min_wait'] > 0:
                left = CONFIG['min_wait'] - (time.time() - strip_since)
                if left > 0.05:
                    if last_state != 'pre_wait':
                        log(f"{C.YELLOW}⏳ {CONFIG['min_wait']:.0f}s ka wait — abhi "
                            f"{left:.1f}s baaki (timer chal raha hai, click nahi){C.RESET}")
                        last_state = 'pre_wait'
                    time.sleep(min(CONFIG['scan_interval'], max(0.05, left)))
                    continue
                if last_state == 'pre_wait':
                    last_state = ''

            # ---- 'Go' dikha (timer khatam): TURANT click ----
            pick_idx, reason, best_score = choose_box(res)
            if (pick_idx is not None
                    and cell_has_word(res['cells'][pick_idx], res.get('click'))):
                # 🛡️ clue cell par click kabhi nahi
                log(f"{C.YELLOW}⚠️ chuna hua cell clue cell hai — click skip{C.RESET}")
                last_state = ''
                continue
            if pick_idx is None or pick_idx == res.get('target_idx'):
                time.sleep(CONFIG['scan_interval'])
                continue

            if (time.time() - last_click) > 2.5:
                box_no = res['box_idx'].index(pick_idx) + 1
                tag = ('match' if reason == 'match'
                       else 'RANDOM — clue ka match nahi mila')
                log(f"{C.GREEN}🟢 'GO' mila → Box{box_no} [{tag}] "
                    f"score {best_score:.2f}{C.RESET}")
                if debug:
                    log('   debug: ' + str(save_debug(frame, res, 'click')))
                if dry_run:
                    log(f"{C.CYAN}🧪 dry-run: click roka gaya{C.RESET}")
                else:
                    click_cell(screen, res['cells'][pick_idx], region, CONFIG['clicks'])
                last_click = time.time()
                _c = res['cells'][pick_idx]
                last_click_pt = ((_c[0] + _c[2]) / 2.0 + (region[0] if region else 0),
                                 (_c[1] + _c[3]) / 2.0 + (region[1] if region else 0))
                pending_sig = res.get('target_sig')
                pending_fp = res.get('fp')
                pending_local = pick_idx
                click_attempts = 1
                # layout rakho: agla CAPTCHA wahi jagah hota hai -> fast
                time.sleep(1.5)
                stable_cell, stable_count = None, 0
                last_state = ''

        except pyautogui.FailSafeException:
            raise
        except KeyboardInterrupt:
            raise
        except Exception as e:
            log(f"⚠️ error: {e}")
            time.sleep(0.8)

        time.sleep(CONFIG['scan_interval'])


# ==================== SELFTEST ====================
def selftest():
    """Environment report — jab kuch samajh na aaye to ye chalao."""
    import importlib
    print("=" * 56)
    print("  SELFTEST — environment report")
    print("=" * 56)
    info = [f"python      : {sys.version.split()[0]} ({platform.architecture()[0]})",
            f"os          : {platform.platform()}",
            f"file        : {os.path.abspath(__file__)}",
            f"cwd         : {os.getcwd()}",
            f"log file    : {LOG_FILE}"]
    ok = True
    for mod, pkg in [('numpy', 'numpy'), ('cv2', 'opencv-python'), ('PIL', 'pillow'),
                     ('pyautogui', 'pyautogui'), ('pytesseract', 'pytesseract')]:
        try:
            m = importlib.import_module(mod)
            ver = getattr(m, '__version__', '?')
            info.append(f"{mod:12s}: OK  {ver}")
        except Exception as e:
            info.append(f"{mod:12s}: MISSING  ({e}) -> pip install {pkg}")
            ok = False
    tp = find_tesseract()
    info.append(f"tesseract   : {tp if tp else 'NOT FOUND -> https://github.com/UB-Mannheim/tesseract/wiki'}")
    if not tp:
        ok = False
    try:
        import pyautogui as pg
        sw, sh = pg.size()
        shot = pg.screenshot()
        info.append(f"screen      : logical {sw}x{sh}, screenshot {shot.size[0]}x{shot.size[1]}, "
                    f"scale {shot.size[0] / float(sw):.2f}x")
    except Exception as e:
        info.append(f"screen      : FAIL ({e})")
        ok = False
    for line in info:
        print(line)
    print("-" * 56)
    print("RESULT:", "✅ sab ready hai" if ok else "⚠️  kuch cheezein missing hain (upar dekho)")
    _log_write("SELFTEST:\n  " + "\n  ".join(info) + f"\n  RESULT ok={ok}")
    return ok


# ==================== MAIN ====================
def doctor(screen, seconds=10.0):
    """
    SELF-DIAGNOSIS: kuch click nahi karta — sirf batata hai ki tool ko kya dikh raha hai.
    Iske files bhej do to exact pata chal jata hai:
        doctor_report.txt      — poori report (screen, DPI, OCR, slot, timing)
        doctor_annotated.png   — screen par kya detect hua (strip/cells/slot boxes)
        doctor_slot_*.png      — timer/GO wali jagah ke crops (state badalne par)
    """
    rep = []

    def say(msg=''):
        print(msg)
        rep.append(re.sub(r'\x1b\[[0-9;]*m', '', str(msg)))

    say('=' * 64)
    say('DOCTOR — self diagnosis (koi click nahi hoga)')
    say('=' * 64)
    say(f"time        : {time.strftime('%Y-%m-%d %H:%M:%S')}")
    try:
        say(f"OS          : {platform.platform()}  python {platform.python_version()}")
    except Exception:
        pass
    say(f"DPI mode    : {getattr(screen, 'dpi_mode', '?')}")
    say(f"screen size : {getattr(screen, 'phys_w', 0)}x{getattr(screen, 'phys_h', 0)} "
        f"(pyautogui {getattr(screen, 'logi_w', 0)}x{getattr(screen, 'logi_h', 0)})")
    say(f"scale       : {getattr(screen, 'scale', 1.0):.2f}x")
    try:
        say(f"tesseract   : {find_tesseract() or 'MISSING'}")
    except Exception:
        pass

    # ---- mouse mapping test (clicks nahi, sirf move) ----
    try:
        import pyautogui as _pg
        sw, sh = _pg.size()
        start = _pg.position()
        for tx, ty in ((sw // 2, sh // 2), (sw // 4, sh // 4), (3 * sw // 4, 3 * sh // 4)):
            _pg.moveTo(tx, ty, duration=0.05)
            time.sleep(0.05)
            gx, gy = _pg.position()
            say(f"mouse test  : asked ({tx},{ty}) -> got ({gx},{gy}) diff=({gx - tx},{gy - ty})")
        _pg.moveTo(start[0], start[1], duration=0.05)
    except Exception as e:
        say(f"mouse test  : FAILED ({e})")

    # ---- kuch second screen dekho ----
    end = time.time() + max(2.0, float(seconds))
    trackers = []
    seen = None
    saved = 0
    times = []
    annot = None
    while time.time() < end:
        t0 = time.time()
        try:
            frame = screen.grab()
            arr = _as_arr(frame)
            gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
            if not trackers:
                words = locate_words(frame)
                reds = _red_click_words(arr)
                found = find_captchas(gray, arr, words)
                say(f"\nframe: OCR-words={len(words)}  laal-label={len(reds)}  "
                    f"CAPTCHA={len(found)}")
                nclick = sum(1 for w in words if 'click' in _clean(w.get('text', '')))
                say(f"       'click' words={nclick}")
                for f in found:
                    say(f"  CAPTCHA strip={tuple(int(v) for v in f['strip'])} "
                        f"cells={len(f['cells'])} target_idx={f['target_idx']} "
                        f"score={f['score']}")
                    trackers.append(f)
                if found:
                    annot = arr.copy()
                    for f in found:
                        x1, y1, x2, y2 = [int(v) for v in f['strip']]
                        cv2.rectangle(annot, (x1, y1), (x2, y2), (0, 0, 255), 2)
                        for c in f['cells']:
                            cv2.rectangle(annot, (int(c[0]), int(c[1])),
                                          (int(c[2]), int(c[3])), (0, 160, 0), 1)
                        h = max(10, y2 - y1)
                        sx0 = x2 - 2
                        sx1 = min(annot.shape[1], x2 + int(2.4 * h))
                        sy0 = max(0, y1 - int(0.15 * h))
                        sy1 = min(annot.shape[0], y2 + int(0.15 * h))
                        cv2.rectangle(annot, (sx0, sy0), (sx1, sy1), (255, 0, 255), 2)
                        cv2.putText(annot, 'slot', (sx0 + 2, max(10, sy0 + 14)),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 0, 255), 1,
                                    cv2.LINE_AA)
            for f in trackers:
                d = {}
                try:
                    st, txt = go_state(arr, (f['strip'][2], f['strip'][1],
                                             f['strip'][2], f['strip'][3]),
                                       detail=d)
                except Exception as e:
                    st, txt = f'ERR {e}', ''
                key = (st, d.get('blobs'), d.get('size'), d.get('holes'))
                say(f"  slot: state={st} blobs={d.get('blobs')} {d.get('size')} "
                    f"holes={d.get('holes')} mode={d.get('mode')} ocr='{txt}'")
                if key != seen:
                    seen = key
                    sl = d.get('slot')
                    if sl:
                        saved += 1
                        try:
                            Image.fromarray(arr[sl[1]:sl[3], sl[0]:sl[2]]).save(
                                f"doctor_slot_{saved}_{_clean(st) or 'x'}.png")
                        except Exception:
                            pass
            times.append(time.time() - t0)
        except Exception as e:
            say(f"  frame error: {e}")
        time.sleep(0.15)

    if times:
        say(f"\nframe time  : avg {sum(times) / len(times) * 1000:.0f} ms, "
            f"max {max(times) * 1000:.0f} ms  ({len(times)} frames)")
    say(f"slot crops  : {saved} files (doctor_slot_*.png)")

    if annot is not None:
        try:
            cv2.polylines(annot, [], True, (0, 0, 0))       # noop
        except Exception:
            pass
        try:
            Image.fromarray(annot).save('doctor_annotated.png')
            say('saved       : doctor_annotated.png')
        except Exception:
            pass
    else:
        say('NOTE        : ek bhi CAPTCHA detect nahi hua — doctor_screen.png bhejo')
        try:
            frame = screen.grab()
            frame.save('doctor_screen.png')
            say('saved       : doctor_screen.png')
        except Exception:
            pass

    try:
        with open('doctor_report.txt', 'w', encoding='utf-8') as fh:
            fh.write('\n'.join(rep) + '\n')
        print(f"\n{C.GREEN}📄 doctor_report.txt + doctor_*.png bach gaye — yahi bhejo{C.RESET}")
    except Exception as e:
        print('report save fail:', e)


def check_image(path):
    """
    Screenshot par offline test — kuch click nahi hota.
    Har CAPTCHA ke liye batata hai: cells, clue cell, har box ka score, chuna hua box.
    Saath me check_<naam>.png bhi bachata hai (hari = chuna hua box, magenta = clue cell).
    """
    if not os.path.exists(path):
        print(f"{C.RED}❌ file nahi mili: {path}{C.RESET}")
        return
    arr = np.array(Image.open(path).convert('RGB'))
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    words = []
    try:
        words = locate_words(Image.fromarray(arr))
    except Exception:
        words = []
    # screen par bahut candidates ho sakte hain -> kai scan chalao (chunked rotation)
    seen = {}
    for _ in range(6):
        for f in find_captchas(gray, arr, words):
            seen[(f['strip'][0] // 24, f['strip'][1] // 24)] = f
    found = list(seen.values())
    print(f"\n{C.BOLD}🖼️  {os.path.basename(path)}  ({arr.shape[1]}x{arr.shape[0]}){C.RESET}")
    print(f"   OCR words: {len(words)}   CAPTCHA mile: {len(found)}")
    if not found:
        print(f"{C.YELLOW}   koi CAPTCHA nahi mila — layout alag lag raha hai{C.RESET}")
        return

    annot = arr.copy()
    for k, f in enumerate(found):
        tr = {'click': f['click'], 'strip': f['strip']}
        reg = _target_region(tr, (arr.shape[1], arr.shape[0]))
        cw = dict(tr['click'])
        cw['x'] -= reg[0]; cw['y'] -= reg[1]
        t0 = time.time()
        res = analyse(arr, region=reg, click_word=cw, check_go=False, go_required=False)
        dt = (time.time() - t0) * 1000.0
        if res.get('status') != 'ok':
            print(f"   CAPTCHA {k+1}: status={res.get('status')} (skip)")
            continue
        cells = res['cells']
        pick, reason, sc = choose_box(res)
        print(f"   CAPTCHA {k+1}: cells={len(cells)} clue=cell{res['target_idx']}  "
              f"glyph={['%.2f' % v for v in (res.get('glyph_scores') or [])]}  "
              f"fused={['%.2f' % v for v in res['scores']]}")
        print(f"      → box cell{pick} [{reason}] score={sc:.2f}  ({dt:.0f} ms)"
              + ("" if reason == 'match' else f"  {C.YELLOW}(pakka nahi){C.RESET}"))

        def _gbox(b, col, th=2):
            cv2.rectangle(annot, (int(b[0]) + reg[0], int(b[1]) + reg[1]),
                          (int(b[2]) + reg[0], int(b[3]) + reg[1]), col, th)

        s = f['strip']
        cv2.rectangle(annot, (int(s[0]), int(s[1])), (int(s[2]), int(s[3])), (0, 0, 255), 1)
        for i, c in enumerate(cells):
            _gbox(c, (255, 0, 255) if i == res['target_idx'] else (0, 140, 0), 1)
        if pick is not None:
            _gbox(cells[pick], (0, 255, 0), 3)

    out = 'check_' + os.path.splitext(os.path.basename(path))[0] + '.png'
    try:
        Image.fromarray(annot).save(out)
        print(f"\n{C.GREEN}📄 {out} bach gaya — hari = chuna hua box, magenta = clue cell{C.RESET}")
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser(description="Surf-Bash CAPTCHA clicker (shape matching)")
    ap.add_argument('--region', help='x,y,w,h (logical coords)')
    ap.add_argument('--manual', action='store_true', help='region select karo')
    ap.add_argument('--once', action='store_true', help='ek baar solve karke exit')
    ap.add_argument('--dry-run', action='store_true', help='sirf batao, click mat karo')
    ap.add_argument('--debug', action='store_true', help='debug/ me image save karo')
    ap.add_argument('--selftest', action='store_true',
                    help='sirf environment check karo (kuch nahi chalega)')
    ap.add_argument('--no-wait-go', action='store_true',
                    help="'Go' ka intezaar mat karo — boxes milte hi click")
    ap.add_argument('--go-timeout', type=float, default=CONFIG['go_timeout'],
                    help="itne second 'Go' na mile to phir bhi click (default 0 = sirf 'Go' par click)")
    ap.add_argument('--single', action='store_true',
                    help='sirf ek CAPTCHA track karo (multi-window off)')
    ap.add_argument('--no-blind', action='store_true',
                    help='CAPTCHA detect na ho to seedha click mat karo')
    ap.add_argument('--blind-after', type=float, default=CONFIG['blind_after'],
                    help='itne second tak detect na ho to blind click (default 1.2)')
    ap.add_argument('--wait', type=float, default=CONFIG['min_wait'],
                    help='CAPTCHA dikhne ke baad itne second click nahi (default 11, 0 = off)')
    ap.add_argument('--min-match', type=float, default=CONFIG['min_match'],
                    help='itne score se kam = clue match kamzor (phir bhi best box click hoga)')
    ap.add_argument('--clicks', type=int, default=1,
                    help='ek box par kitne clicks (1-3, default 1)')
    ap.add_argument('--calibrate', action='store_true',
                    help='screenshot/click mapping check (kuch click nahi)')
    ap.add_argument('--click-test', action='store_true',
                    help='clicks kaam kar rahe hain ya nahi — safe test')
    ap.add_argument('--interval', type=float, default=CONFIG['scan_interval'])
    ap.add_argument('--check', metavar='PNG',
                    help='screenshot par offline test (kuch click nahi) — scores + annotated PNG')
    ap.add_argument('--doctor', action='store_true',
                    help='self-diagnosis: kya detect ho raha hai (kuch click nahi), report banao')
    ap.add_argument('--doctor-seconds', type=float, default=10.0,
                    help='doctor kitne second screen dekhe (default 10)')
    ap.add_argument('--no-pause', action='store_true')
    args = ap.parse_args()

    CONFIG['scan_interval'] = args.interval
    CONFIG['debug'] = args.debug
    CONFIG['clicks'] = max(1, min(3, args.clicks))
    CONFIG['min_match'] = args.min_match
    CONFIG['min_wait'] = max(0.0, args.wait)
    CONFIG['blind_click'] = not args.no_blind
    CONFIG['blind_after'] = max(0.2, args.blind_after)
    CONFIG['go_timeout'] = max(0.0, args.go_timeout)

    if args.selftest:
        selftest()
        if not args.no_pause:
            try:
                input('\nENTER dabao...')
            except (EOFError, KeyboardInterrupt):
                pass
        return

    try:
        if args.check:
            ensure_deps()          # OCR optional hai — geometry fallback chalta hai
            check_image(args.check)
            return

        ensure_deps()
        ensure_tesseract()
        print(f"\n{C.BOLD}🎯 Surf-Bash CAPTCHA Clicker v2 (shape matching){C.RESET}")
        print("=" * 56)

        screen = Screen()

        if args.doctor:
            doctor(screen, args.doctor_seconds)
            return

        if args.calibrate:
            calibrate(screen)
            return

        if args.click_test:
            click_test(screen)
            return

        region = None
        if args.region:
            region = parse_region(args.region)
            log(f"📌 Region (cmd): {region}")
        elif args.manual:
            region = load_region()
            if region:
                log(f"📌 Saved region: {region}  (naya chahiye to region.txt delete karo)")
            else:
                region = pick_region()
                log(f"📌 Region saved: {region}")
        else:
            log("📌 Mode: full-screen auto-detect (browser background me bhi)")

        if args.once:
            solve_now(screen, region, dry_run=args.dry_run, debug=args.debug)
        elif region is None and not args.single:
            run_multi(screen, None, dry_run=args.dry_run, debug=args.debug,
                      go_required=not args.no_wait_go)
        else:
            run_auto(screen, region, dry_run=args.dry_run, debug=args.debug,
                     go_required=not args.no_wait_go)

    except KeyboardInterrupt:
        print(f"\n{C.YELLOW}⏹ Stop ho gaya.{C.RESET}")
    except pyautogui.FailSafeException:
        print(f"\n{C.YELLOW}⏹ Emergency stop (mouse corner par tha).{C.RESET}")
    finally:
        if not args.no_pause:
            try:
                input(f"\n{C.CYAN}Band karne ke liye ENTER dabao...{C.RESET}")
            except EOFError:
                pass


def _banner():
    """Startup info — debug ke liye zaroori."""
    _log_write('\n' + '=' * 60)
    _log_write(f'START {time.strftime("%Y-%m-%d %H:%M:%S")}')
    _log_write(f'python  : {sys.version.split()[0]} ({platform.architecture()[0]})')
    _log_write(f'os      : {platform.system()} {platform.release()}')
    _log_write(f'file    : {os.path.abspath(__file__)}')
    _log_write(f'cwd     : {os.getcwd()}')


if __name__ == '__main__':
    _banner()
    try:
        main()
    except SystemExit:
        pass
    except KeyboardInterrupt:
        print(f"\n{C.YELLOW}⏹ Stop.{C.RESET}")
    except BaseException:
        crash_report(*sys.exc_info())
        try:
            input('ENTER dabao...')
        except Exception:
            pass
