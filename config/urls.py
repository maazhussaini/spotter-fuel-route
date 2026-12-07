from django.urls import path

from routing.views import TripMapView, TripView

urlpatterns = [
    path("api/route/", TripView.as_view(), name="trip"),
    path("api/route/map/", TripMapView.as_view(), name="trip-map"),
]
