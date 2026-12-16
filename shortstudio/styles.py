"""Hazır görünüm şablonları. Renkler #RRGGBB."""

STYLES = {
    "sanayi": {
        "name": "Sanayi (turuncu, güçlü)",
        "label": "Sanayi (turuncu, güçlü)",
        "accent": "#FF6A13", "accent_text": "#111111", "emph": "#FFD23F",
        "caption_font": "montserrat_black", "caption_size": 92, "caption_stroke": 9,
        "caption_mode": "pop",
        "title_font": "montserrat_black", "title_size": 84, "title_bg": "#FFFFFF",
        "title_fg": "#111111",
        "label_font": "montserrat_xbold", "label_size": 58,
        "grade": {"contrast": 1.10, "saturation": 1.15, "vignette": 0.28, "warm": 0.02},
        "bar": True,
    },
    "viral": {
        "name": "Viral (sarı, enerjik)",
        "label": "Viral (sarı vurgu)",
        "accent": "#FFE11A", "accent_text": "#111111", "emph": "#3DFF7A",
        "caption_font": "montserrat_black", "caption_size": 96, "caption_stroke": 10,
        "caption_mode": "pop",
        "title_font": "montserrat_black", "title_size": 86, "title_bg": "#FFE11A",
        "title_fg": "#111111",
        "label_font": "montserrat_xbold", "label_size": 58,
        "grade": {"contrast": 1.12, "saturation": 1.2, "vignette": 0.25, "warm": 0.0},
        "bar": True,
    },
    "temiz": {
        "name": "Temiz (mavi, sade)",
        "label": "Temiz (sade, kurumsal)",
        "accent": "#2F6BFF", "accent_text": "#FFFFFF", "emph": "#8FB3FF",
        "caption_font": "poppins_xbold", "caption_size": 80, "caption_stroke": 0,
        "caption_mode": "box",
        "title_font": "poppins_xbold", "title_size": 76, "title_bg": "#FFFFFF",
        "title_fg": "#0E1116",
        "label_font": "poppins_bold", "label_size": 54,
        "grade": {"contrast": 1.05, "saturation": 1.05, "vignette": 0.15, "warm": 0.0},
        "bar": True,
    },
}

DEFAULT_STYLE = "sanayi"


def get(name):
    return STYLES.get(name) or STYLES[DEFAULT_STYLE]
