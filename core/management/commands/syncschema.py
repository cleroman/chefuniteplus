"""Synchronise la base avec les modeles en AJOUTANT les tables et colonnes manquantes (jamais de suppression)."""
from django.apps import apps
from django.core.management.base import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = "Ajoute les tables et colonnes manquantes (synchronisation additive)."

    def handle(self, *args, **opts):
        added = 0
        with connection.cursor() as cur:
            tables = set(connection.introspection.table_names(cur))
        for model in apps.get_app_config("core").get_models():
            table = model._meta.db_table
            if table not in tables:
                with connection.schema_editor() as editor:
                    editor.create_model(model)
                self.stdout.write("table creee : " + table)
                added += 1
                continue
            with connection.cursor() as cur:
                existing = {c.name for c in connection.introspection.get_table_description(cur, table)}
            for field in model._meta.local_fields:
                if field.column in existing:
                    continue
                try:
                    with connection.schema_editor() as editor:
                        editor.add_field(model, field)
                    self.stdout.write("colonne ajoutee : " + table + "." + field.column)
                    added += 1
                except Exception as exc:
                    self.stderr.write("impossible d'ajouter " + table + "." + field.column + " : " + str(exc))
            for m2m in model._meta.local_many_to_many:
                through = m2m.remote_field.through
                if through._meta.auto_created and through._meta.db_table not in tables:
                    with connection.schema_editor() as editor:
                        editor.create_model(through)
                    added += 1
        self.stdout.write(self.style.SUCCESS("Synchronisation terminee (" + str(added) + " changement(s))."))
