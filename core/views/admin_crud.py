"""Console de données de l'Admin général (/admin/) : lecture, création, modification, suppression.

Équivalent sobre de l'admin Django, sans django.contrib.auth : accès réservé au rôle admin (2FA exigée),
chaque écriture est journalisée dans le journal d'audit chaîné. Les champs secrets (empreintes, secrets 2FA)
ne sont jamais affichés ni modifiables ; le journal d'audit et les connexions sont en lecture seule.
"""
from __future__ import annotations

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import ProtectedError
from django.http import Http404
from django.shortcuts import redirect, render

from .. import models as m
from ..decorators import access
from ..services import audit
from .auth import _hasher
from .. import security

# slug -> (modèle, libellé, lecture seule)
REGISTRY = {
    "users": (m.User, "Utilisateurs", False),
    "apparence": (m.SiteSetting, "Apparence du site", False),
    "provinces": (m.Province, "Provinces", False),
    "districts": (m.District, "Districts", False),
    "niveaux": (m.Niveau, "Niveaux", False),
    "taux": (m.ExchangeRate, "Taux de change", False),
    "formations": (m.Formation, "Formations", False),
    "modules": (m.Module, "Modules", False),
    "inscriptions": (m.Enrollment, "Inscriptions", False),
    "comptes-paiement": (m.PaymentAccount, "Comptes de paiement", False),
    "paiements": (m.Payment, "Paiements", False),
    "groupes": (m.Groupe, "Groupes", False),
    "comite": (m.ComiteMember, "Membres de comité", False),
    "rapports": (m.Rapport, "Rapports", False),
    "documents-legaux": (m.LegalDocument, "Documents légaux", False),
    "demandes-niveau": (m.NiveauRequest, "Demandes de niveau", False),
    "justificatifs": (m.Justificatif, "Justificatifs", True),
    "invitations": (m.Invitation, "Invitations", True),
    "consentements": (m.Consent, "Consentements", True),
    "connexions": (m.LoginEvent, "Journal des connexions", True),
    "audit": (m.AuditLog, "Journal d'audit", True),
}
HIDDEN_FIELDS = {"password_hash", "photo_storage_key", "syllabus_storage_key", "fiche_technique_storage_key",
                 "storage_key", "code_hash", "reference_hash", "otp_hash", "token_hash"}
SENSITIVE_ROLES = {"admin", "dpg", "dp"}


def _callback(field, **kwargs):
    if isinstance(field, models.DateField) and not isinstance(field, models.DateTimeField):
        kwargs["widget"] = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    elif isinstance(field, models.DateTimeField):
        kwargs["widget"] = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
    return field.formfield(**kwargs)


def _form_class(model):
    exclude = [f.name for f in model._meta.fields if f.name in HIDDEN_FIELDS]
    base = forms.ModelForm
    if model is m.User:
        class UserForm(forms.ModelForm):
            new_password = forms.CharField(label="Mot de passe (laisser vide pour ne pas changer)", required=False,
                                           widget=forms.PasswordInput(render_value=False))

            def clean(self):
                data = super().clean()
                pw = data.get("new_password")
                if not self.instance.pk and not pw:
                    self.add_error("new_password", "Mot de passe obligatoire à la création.")
                if pw:
                    problems = security.password_problems(pw, data.get("email", ""))
                    if problems:
                        self.add_error("new_password", " ".join(problems))
                if data.get("email"):
                    data["email"] = data["email"].strip().lower()
                return data
        base = UserForm
    return forms.modelform_factory(model, form=base, exclude=exclude, formfield_callback=_callback)


def _entry(slug):
    if slug not in REGISTRY:
        raise Http404
    model, label, readonly = REGISTRY[slug]
    return model, label, readonly


def _get(model, pk):
    try:
        return model.objects.filter(pk=pk).first()
    except (ValueError, ValidationError):
        return None


def _columns(model):
    cols = [f for f in model._meta.fields if f.name not in HIDDEN_FIELDS and not f.primary_key
            and not isinstance(f, (models.BinaryField, models.TextField))]
    return cols[:6]


@access("admin")
def index(request):
    rows = [{"slug": s, "label": label, "count": model.objects.count(), "readonly": ro}
            for s, (model, label, ro) in REGISTRY.items()]
    return render(request, "admin/index.html", {"rows": rows})


@access("admin")
def listing(request, slug):
    model, label, readonly = _entry(slug)
    cols = _columns(model)
    order = "-pk" if model is m.AuditLog or model is m.LoginEvent else "pk"
    page = Paginator(model.objects.all().order_by(order), 50).get_page(request.GET.get("page"))
    rows = []
    for obj in page:
        cells = []
        for f in cols:
            v = getattr(obj, f.name)
            cells.append("" if v is None else (v.strftime("%d/%m/%Y %H:%M") if hasattr(v, "hour") else str(v)))
        rows.append({"pk": obj.pk, "cells": cells})
    return render(request, "admin/list.html", {"slug": slug, "label": label, "readonly": readonly,
                                                "headers": [f.verbose_name for f in cols], "rows": rows, "page": page})


@access("admin")
def edit(request, slug, pk=None):
    model, label, readonly = _entry(slug)
    if readonly:
        raise Http404
    instance = None
    if pk is not None:
        instance = _get(model, pk)
        if not instance:
            raise Http404
    Form = _form_class(model)
    form = Form(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if model is m.User:
            pw = form.cleaned_data.get("new_password")
            if pw:
                obj.password_hash = _hasher.hash(pw)
            elif not obj.pk:
                obj.password_hash = "!"
            if settings.MFA_REQUIRED and obj.role in SENSITIVE_ROLES and obj.status == "actif" and not obj.mfa_enabled:
                obj.status = "mfa_requise"          # la 2FA reste obligatoire pour les rôles sensibles
                messages.info(request, "Statut forcé à « mfa_requise » : la 2FA doit d'abord être configurée.")
        obj.save()
        form.save_m2m()
        audit(request.cup, "admin_modification" if instance else "admin_creation", model.__name__, obj.pk)
        messages.success(request, "Enregistré.")
        return redirect("admin_list", slug=slug)
    return render(request, "admin/form.html", {"slug": slug, "label": label, "form": form, "creating": instance is None})


@access("admin")
def delete(request, slug, pk):
    model, label, readonly = _entry(slug)
    if readonly or request.method != "POST":
        raise Http404
    obj = _get(model, pk)
    if not obj:
        raise Http404
    if model is m.User and str(obj.pk) == request.cup["id"]:
        messages.error(request, "Vous ne pouvez pas supprimer votre propre compte ici.")
        return redirect("admin_list", slug=slug)
    try:
        obj.delete()
    except ProtectedError:
        messages.error(request, "Suppression impossible : d'autres données en dépendent.")
        return redirect("admin_list", slug=slug)
    audit(request.cup, "admin_suppression", model.__name__, pk)
    messages.success(request, "Supprimé.")
    return redirect("admin_list", slug=slug)
