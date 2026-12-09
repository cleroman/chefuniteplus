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
    unread, promo_pending = 0, False
    if cup:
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
    in_app = "ChefunitApp" in request.META.get("HTTP_USER_AGENT", "") or request.COOKIES.get("cup_app") == "1"
    return {"in_app": in_app, "unread": unread, "promo_pending": promo_pending, "cup": cup, "role_label": ROLE_LABELS.get(cup["role"], "") if cup else "", "initial": initial,
            "site_cfg": site_config()}
