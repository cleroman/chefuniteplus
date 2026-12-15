import re

PHONE_RE = re.compile(r"Android.*Mobile|iPhone|iPod|Windows Phone|Mobile Safari|Opera Mini", re.I)

ROLE_LABELS = {"apprenant": "Apprenant", "formateur": "Formateur", "dp": "Directeur provincial",
               "dpg": "Directeur général pédagogique", "admin": "Administrateur"}

DEFAULT_SITE = {"site_name": "Chefuniteplus", "tagline": "", "primary": "#5b2a86", "secondary": "#8b8456",
                "announcement": "", "version": "0"}


def site_config() -> dict:
    """Réglages d'apparence ; valeurs par défaut si la table n'existe pas encore (avant migrate)."""
    try:
        from .models import SiteSetting
        s = SiteSetting.objects.first()
    except Exception:
        s = None
    if not s:
        return dict(DEFAULT_SITE)
    return {"site_name": s.site_name, "tagline": s.tagline, "primary": s.primary, "secondary": s.secondary,
            "announcement": s.announcement, "version": str(int(s.updated_at.timestamp()))}


def site(request):
    cup = getattr(request, "cup", None)
    initial = ((cup.get("prenom") or cup["email"])[:1].upper()) if cup else ""
    unread, promo_pending, has_photo = 0, False, False
    if cup:
        try:
            from .models import User
            has_photo = bool(User.objects.filter(id=cup["id"]).exclude(photo_storage_key="").exists())
        except Exception:
            has_photo = False
        try:
            from .models import Notification
            unread = Notification.objects.filter(user_id=cup["id"], read_at__isnull=True).count()
        except Exception:
            unread = 0
        try:
            from .models import Promotion
            promo_pending = Promotion.objects.filter(user_id=cup["id"], status="en_attente").exists()
        except Exception:
            promo_pending = False
    ua = request.META.get("HTTP_USER_AGENT", "")
    webview = "ChefunitApp" in ua
    phone = bool(PHONE_RE.search(ua))
    vue = request.COOKIES.get("cup_vue", "")  # « pc » : l'utilisateur a demandé la version ordinateur
    in_app = webview or request.COOKIES.get("cup_app") == "1" or (phone and vue != "pc") or vue == "mobile"
    return {"has_photo": has_photo, "in_app": in_app, "can_switch_vue": not webview, "is_phone": phone, "vue_is_mobile": in_app, "unread": unread, "promo_pending": promo_pending, "cup": cup, "role_label": ROLE_LABELS.get(cup["role"], "") if cup else "", "initial": initial,
            "site_cfg": site_config()}
