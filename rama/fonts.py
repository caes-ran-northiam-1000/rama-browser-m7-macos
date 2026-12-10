"""Font preferences: UI font + optional page-wide font override."""
import json

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from . import state
from .config import DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE, DEFAULT_FONT_STYLE


def load_font_state():
    S = state.S
    state.FONT_STATE.update({
        "family": S.value("font_family", DEFAULT_FONT_FAMILY, type=str),
        "style": S.value("font_style", DEFAULT_FONT_STYLE, type=str),
        "size": S.value("font_size", DEFAULT_FONT_SIZE, type=int),
        "override": S.value("font_override", False, type=bool),
        "ui": S.value("font_ui", False, type=bool),
    })


def save_font_state():
    S, F = state.S, state.FONT_STATE
    S.setValue("font_family", F["family"])
    S.setValue("font_style", F["style"])
    S.setValue("font_size", F["size"])
    S.setValue("font_override", F["override"])
    S.setValue("font_ui", F["ui"])
    S.sync()


def _num(value):
    return int(getattr(value, "value", value))


def style_traits(family, style):
    """(weight 100-900, italic) for a family/style pair."""
    try:
        f = QFontDatabase.font(family, style, 12)
        return _num(f.weight()), bool(f.italic())
    except Exception:
        return 400, False


def variant_font(family, style, pixel_size):
    font = QFontDatabase.font(family, style, 12)
    font.setPixelSize(pixel_size)
    return font


def apply_ui_font():
    F = state.FONT_STATE
    if F["ui"]:
        QApplication.setFont(variant_font(F["family"], F["style"], 13))
    else:
        QApplication.setFont(QFont(state.DEFAULT_APP_FONT))


def build_font_js(st):
    if st["override"]:
        family = st["family"].replace("'", "").replace("\\", "")
        fam = f"'{family}', sans-serif"
        size = int(st["size"])
        weight, italic = style_traits(st["family"], st["style"])
        extra = ""
        if weight != 400:
            extra += f"font-weight:{weight} !important;"
        if italic:
            extra += "font-style:italic !important;"
        skip = (
            ":not(i):not(svg):not(svg *):not(code):not(pre):not(kbd):not(samp)"
            ":not([class*='icon' i]):not([class*='fa-' i])"
            ":not([class*='material' i]):not([class*='glyph' i])"
        )
        css = (
            f"html,html body{{font-family:{fam} !important;"
            f"font-size:{size}px !important;{extra}}}"
            f":where(html body *{skip}){{font-family:{fam} !important;"
            f"font-size:inherit !important;{extra}}}"
            "html body h1{font-size:2em !important}"
            "html body h2{font-size:1.5em !important}"
            "html body h3{font-size:1.17em !important}"
            "html body h4{font-size:1em !important}"
            "html body h5{font-size:.83em !important}"
            "html body h6{font-size:.67em !important}"
            "html body small,html body sub,html body sup{font-size:.83em !important}"
        )
    else:
        css = ""
    return (
        "(function(){var id='rama-font-override';var css=" + json.dumps(css) + ";"
        "function apply(){var root=document.head||document.documentElement;"
        "if(!root)return false;var s=document.getElementById(id);"
        "if(!css){if(s)s.remove();return true;}"
        "if(!s){s=document.createElement('style');s.id=id;root.appendChild(s);}"
        "s.textContent=css;return true;}"
        "if(!apply()){new MutationObserver(function(m,o){if(apply())o.disconnect();})"
        ".observe(document,{childList:true,subtree:true});}})();"
    )
