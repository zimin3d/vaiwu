#!/usr/bin/env python3
"""Import high-resolution Android sprites from `vaiwu-android/app/src/main/assets`
into the ESP32-S3 LVGL 9.5 firmware (`components/ui/src/sprites.c` and
`components/ui/include/vaiwu/ui/sprites.h`) and refresh preview PNGs in `assets/`.

Converts:
  - 8 characters x 7 emotions -> 96x128 LV_COLOR_FORMAT_RGB565A8 (36,864 B each)
  - 6 battle monsters         -> 96x96  LV_COLOR_FORMAT_RGB565A8 (27,648 B each)
  - 4 outdoor backdrops       -> 320x140 LV_COLOR_FORMAT_RGB565  (89,600 B each)
  - 4 home interiors          -> 320x140 LV_COLOR_FORMAT_RGB565  (89,600 B each)

Pixel format matches `DisplayDriver.cpp` (`esp_lvgl_port` `swap_bytes = true`):
little-endian RGB565 plane followed by an 8-bit alpha plane for RGB565A8.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from PIL import Image, ImageOps

W, H = 96, 128
MW, MH = 96, 96
BG_W, BG_H = 320, 140
PREVIEW_BG = (24, 18, 43)  # matches kBgColor in VaiwuUi.cpp

CHARS = ["aoi", "hina", "rin", "yuki", "akane", "unicorn", "kolobok", "vesper"]
EMOTIONS = ["idle", "happy", "sad", "angry", "sleepy", "sick", "dead"]
MONSTERS = ["slime", "bat", "shroom", "fox", "ghost", "golem"]
BG_PHASES = ["morning", "day", "evening", "night"]


def fit_rgba(src: Image.Image, target_w: int, target_h: int, *, bottom_align: bool) -> Image.Image:
    """Proportionally downscales an RGBA sprite onto a transparent (target_w, target_h) canvas."""
    rgba = src.convert("RGBA")
    scale = min(target_w / rgba.width, target_h / rgba.height)
    new_w = max(1, round(rgba.width * scale))
    new_h = max(1, round(rgba.height * scale))
    resized = rgba.resize((new_w, new_h), Image.LANCZOS)

    canvas = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    offset_x = (target_w - new_w) // 2
    offset_y = (target_h - new_h) if bottom_align else (target_h - new_h) // 2
    canvas.paste(resized, (offset_x, offset_y), resized)
    return canvas


def fit_rgb_cover(src: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Center-crops and resizes an opaque backdrop to exact (target_w, target_h) RGB."""
    return ImageOps.fit(src.convert("RGB"), (target_w, target_h), method=Image.LANCZOS, centering=(0.5, 0.5))


def to_rgb565(img: Image.Image) -> bytes:
    out = bytearray(img.width * img.height * 2)
    idx = 0
    for r, g, b in img.getdata():
        v = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
        out[idx] = v & 0xFF
        out[idx + 1] = (v >> 8) & 0xFF
        idx += 2
    return bytes(out)


def to_rgb565a8(img: Image.Image) -> bytes:
    """Encodes LVGL 9.5 RGB565A8: little-endian RGB565 plane followed by A8 alpha plane."""
    pixel_count = img.width * img.height
    color = bytearray(pixel_count * 2)
    alpha = bytearray(pixel_count)
    c_idx = 0
    a_idx = 0
    for r, g, b, a in img.getdata():
        if a == 0:
            color[c_idx] = 0
            color[c_idx + 1] = 0
            alpha[a_idx] = 0
        else:
            v = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
            color[c_idx] = v & 0xFF
            color[c_idx + 1] = (v >> 8) & 0xFF
            alpha[a_idx] = a
        c_idx += 2
        a_idx += 1
    return bytes(color) + bytes(alpha)


def write_c_array(c, var_name: str, data: bytes) -> None:
    c.write(f"static const uint8_t {var_name}[{len(data)}] = {{\n")
    for i in range(0, len(data), 24):
        c.write("    " + ",".join(str(b) for b in data[i : i + 24]) + ",\n")
    c.write("};\n\n")


def main() -> None:
    firmware_root = Path(__file__).resolve().parents[1]
    default_android_assets = firmware_root.parents[2] / "app" / "src" / "main" / "assets"

    parser = argparse.ArgumentParser(description="Port Android PNG sprites to ESP32-S3 LVGL 9.5 C arrays.")
    parser.add_argument(
        "--android-assets",
        type=Path,
        default=default_android_assets,
        help="Path to vaiwu-android/app/src/main/assets",
    )
    args = parser.parse_args()
    src_dir: Path = args.android_assets.resolve()
    if not src_dir.is_dir():
        raise SystemExit(f"Android assets directory not found: {src_dir}")

    assets_dir = firmware_root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    char_imgs: dict[tuple[str, str], Image.Image] = {}
    for char in CHARS:
        for emo in EMOTIONS:
            src_path = src_dir / f"sprite_{char}_{emo}.png"
            if not src_path.is_file():
                raise SystemExit(f"Missing Android character sprite: {src_path}")
            with Image.open(src_path) as im:
                fitted = fit_rgba(im, W, H, bottom_align=True)
            char_imgs[(char, emo)] = fitted
            fitted.save(assets_dir / f"sprite_{char}_{emo}.png")

    mon_imgs: dict[str, Image.Image] = {}
    for kind in MONSTERS:
        src_path = src_dir / f"monster_{kind}.png"
        if not src_path.is_file():
            raise SystemExit(f"Missing Android monster sprite: {src_path}")
        with Image.open(src_path) as im:
            fitted = fit_rgba(im, MW, MH, bottom_align=False)
        mon_imgs[kind] = fitted
        fitted.save(assets_dir / f"monster_{kind}.png")

    bg_imgs: dict[str, Image.Image] = {}
    home_imgs: dict[str, Image.Image] = {}
    for phase in BG_PHASES:
        bg_src = src_dir / f"bg_{phase}.png"
        home_src = src_dir / f"home_{phase}.png"
        if not bg_src.is_file() or not home_src.is_file():
            raise SystemExit(f"Missing Android backdrop for phase {phase}: {bg_src} / {home_src}")
        with Image.open(bg_src) as im:
            bg_imgs[phase] = fit_rgb_cover(im, BG_W, BG_H)
            bg_imgs[phase].save(assets_dir / f"bg_{phase}.png")
        with Image.open(home_src) as im:
            home_imgs[phase] = fit_rgb_cover(im, BG_W, BG_H)
            home_imgs[phase].save(assets_dir / f"home_{phase}.png")

    # Refresh preview contact sheets
    mpad = 8
    mon_grid = Image.new("RGB", (mpad + len(MONSTERS) * (MW + mpad), MH + 2 * mpad), PREVIEW_BG)
    for i, kind in enumerate(MONSTERS):
        mon_grid.paste(mon_imgs[kind], (mpad + i * (MW + mpad), mpad), mon_imgs[kind])
    mon_grid.resize((mon_grid.width * 2, mon_grid.height * 2), Image.NEAREST).save(assets_dir / "monsters_preview.png")

    pad = 6
    bg_grid = Image.new("RGB", (pad + 2 * (BG_W + pad), pad + 2 * (BG_H + pad)), PREVIEW_BG)
    home_grid = Image.new("RGB", (pad + 2 * (BG_W + pad), pad + 2 * (BG_H + pad)), PREVIEW_BG)
    for i, phase in enumerate(BG_PHASES):
        bg_grid.paste(bg_imgs[phase], (pad + (i % 2) * (BG_W + pad), pad + (i // 2) * (BG_H + pad)))
        home_grid.paste(home_imgs[phase], (pad + (i % 2) * (BG_W + pad), pad + (i // 2) * (BG_H + pad)))
    bg_grid.save(assets_dir / "bg_preview.png")
    home_grid.save(assets_dir / "home_preview.png")

    pad = 8
    grid = Image.new("RGB", (pad + len(EMOTIONS) * (W + pad), pad + len(CHARS) * (H + pad)), PREVIEW_BG)
    for r, char in enumerate(CHARS):
        for cc, emo in enumerate(EMOTIONS):
            grid.paste(char_imgs[(char, emo)], (pad + cc * (W + pad), pad + r * (H + pad)), char_imgs[(char, emo)])
    grid.resize((grid.width * 2, grid.height * 2), Image.NEAREST).save(assets_dir / "sprites_preview.png")

    c_path = firmware_root / "components" / "ui" / "src" / "sprites.c"
    h_path = firmware_root / "components" / "ui" / "include" / "vaiwu" / "ui" / "sprites.h"

    total_bytes = 0
    with c_path.open("w", encoding="utf-8", newline="\n") as c:
        c.write("/* Auto-generated by tools/import_android_sprites.py - do not edit by hand. */\n")
        c.write('#include "vaiwu/ui/sprites.h"\n\n')
        for char in CHARS:
            for emo in EMOTIONS:
                data = to_rgb565a8(char_imgs[(char, emo)])
                assert len(data) == W * H * 3
                total_bytes += len(data)
                name = f"{char}_{emo}"
                write_c_array(c, f"sprite_{name}_map", data)
                c.write(f"const lv_image_dsc_t vaiwu_sprite_{name} = {{\n")
                c.write("    .header = {\n        .magic = LV_IMAGE_HEADER_MAGIC,\n")
                c.write("        .cf = LV_COLOR_FORMAT_RGB565A8,\n")
                c.write(f"        .w = {W},\n        .h = {H},\n        .stride = {W * 2},\n    }},\n")
                c.write(f"    .data_size = {len(data)},\n    .data = sprite_{name}_map,\n}};\n\n")

        for phase in BG_PHASES:
            data = to_rgb565(bg_imgs[phase])
            assert len(data) == BG_W * BG_H * 2
            total_bytes += len(data)
            write_c_array(c, f"bg_{phase}_map", data)
            c.write(f"const lv_image_dsc_t vaiwu_bg_{phase} = {{\n")
            c.write("    .header = {\n        .magic = LV_IMAGE_HEADER_MAGIC,\n")
            c.write("        .cf = LV_COLOR_FORMAT_RGB565,\n")
            c.write(f"        .w = {BG_W},\n        .h = {BG_H},\n        .stride = {BG_W * 2},\n    }},\n")
            c.write(f"    .data_size = {len(data)},\n    .data = bg_{phase}_map,\n}};\n\n")

        for kind in MONSTERS:
            data = to_rgb565a8(mon_imgs[kind])
            assert len(data) == MW * MH * 3
            total_bytes += len(data)
            write_c_array(c, f"monster_{kind}_map", data)
            c.write(f"const lv_image_dsc_t vaiwu_monster_{kind} = {{\n")
            c.write("    .header = {\n        .magic = LV_IMAGE_HEADER_MAGIC,\n")
            c.write("        .cf = LV_COLOR_FORMAT_RGB565A8,\n")
            c.write(f"        .w = {MW},\n        .h = {MH},\n        .stride = {MW * 2},\n    }},\n")
            c.write(f"    .data_size = {len(data)},\n    .data = monster_{kind}_map,\n}};\n\n")

        c.write("/* Battle monsters, order matches vaiwu::game::MonsterKind. */\n")
        c.write(f"const lv_image_dsc_t* const vaiwu_monsters[{len(MONSTERS)}] = {{\n")
        c.write("    " + ", ".join(f"&vaiwu_monster_{k}" for k in MONSTERS) + ",\n};\n\n")

        c.write("/* Time-of-day order: morning, day, evening, night. */\n")
        c.write(f"const lv_image_dsc_t* const vaiwu_bgs[{len(BG_PHASES)}] = {{\n")
        c.write("    " + ", ".join(f"&vaiwu_bg_{ph}" for ph in BG_PHASES) + ",\n};\n\n")

        for phase in BG_PHASES:
            data = to_rgb565(home_imgs[phase])
            assert len(data) == BG_W * BG_H * 2
            total_bytes += len(data)
            write_c_array(c, f"home_{phase}_map", data)
            c.write(f"const lv_image_dsc_t vaiwu_home_{phase} = {{\n")
            c.write("    .header = {\n        .magic = LV_IMAGE_HEADER_MAGIC,\n")
            c.write("        .cf = LV_COLOR_FORMAT_RGB565,\n")
            c.write(f"        .w = {BG_W},\n        .h = {BG_H},\n        .stride = {BG_W * 2},\n    }},\n")
            c.write(f"    .data_size = {len(data)},\n    .data = home_{phase}_map,\n}};\n\n")

        c.write("/* Home interior, same phase order (window sky follows the clock). */\n")
        c.write(f"const lv_image_dsc_t* const vaiwu_homes[{len(BG_PHASES)}] = {{\n")
        c.write("    " + ", ".join(f"&vaiwu_home_{ph}" for ph in BG_PHASES) + ",\n};\n\n")

        c.write("/* [character][emotion] lookup, order matches vaiwu::game::CharacterId & Emotion. */\n")
        c.write(f"const lv_image_dsc_t* const vaiwu_sprites[{len(CHARS)}][{len(EMOTIONS)}] = {{\n")
        for char in CHARS:
            row = ", ".join(f"&vaiwu_sprite_{char}_{emo}" for emo in EMOTIONS)
            c.write(f"    {{{row}}},\n")
        c.write("};\n")

    with h_path.open("w", encoding="utf-8", newline="\n") as h:
        h.write("/* Auto-generated by tools/import_android_sprites.py - do not edit by hand. */\n")
        h.write('#pragma once\n\n#include "lvgl.h"\n\n#ifdef __cplusplus\nextern "C" {\n#endif\n\n')
        for char in CHARS:
            for emo in EMOTIONS:
                h.write(f"extern const lv_image_dsc_t vaiwu_sprite_{char}_{emo};\n")
        h.write(f"\nextern const lv_image_dsc_t* const vaiwu_sprites[{len(CHARS)}][{len(EMOTIONS)}];\n")
        h.write("\n/* Main-screen scene backdrops (320x140, opaque), one per time of\n")
        h.write(" * day: morning, day, evening, night (see vaiwu_bgs order). */\n")
        for phase in BG_PHASES:
            h.write(f"extern const lv_image_dsc_t vaiwu_bg_{phase};\n")
        h.write(f"extern const lv_image_dsc_t* const vaiwu_bgs[{len(BG_PHASES)}];\n")
        h.write("\n/* Home interior (main screen), same phase order. */\n")
        for phase in BG_PHASES:
            h.write(f"extern const lv_image_dsc_t vaiwu_home_{phase};\n")
        h.write(f"extern const lv_image_dsc_t* const vaiwu_homes[{len(BG_PHASES)}];\n")
        h.write("\n/* Battle monsters (96x96, transparent), order = MonsterKind. */\n")
        for kind in MONSTERS:
            h.write(f"extern const lv_image_dsc_t vaiwu_monster_{kind};\n")
        h.write(f"extern const lv_image_dsc_t* const vaiwu_monsters[{len(MONSTERS)}];\n")
        h.write("\n#ifdef __cplusplus\n}\n#endif\n")

    print(
        f"Imported {len(CHARS)}x{len(EMOTIONS)} character sprites, {len(MONSTERS)} monsters, "
        f"{len(BG_PHASES)} bgs, {len(BG_PHASES)} homes ({total_bytes:,} bytes total in flash .rodata)."
    )


if __name__ == "__main__":
    main()
