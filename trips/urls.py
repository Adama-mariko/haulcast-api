from django.urls import path

from .views import CorridorView, HealthView, PlacesView, PlanView

urlpatterns = [
    path("health", HealthView.as_view()),
    path("places", PlacesView.as_view()),
    path("plan", PlanView.as_view()),
    path("corridor", CorridorView.as_view()),
]
