from django.apps import AppConfig


class RoutingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "routing"

    def ready(self):
        # Warm the in-memory indexes at startup so the first request is fast.
        from .services.places import load_places
        from .services.stations import load_stations

        load_stations()
        load_places()
