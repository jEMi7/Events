from django.urls import path
from . import views

urlpatterns = [
    path('csrf/', views.CsrfView.as_view()),
    path('config/', views.AuthConfigView.as_view()),
    path('enter/', views.EnterView.as_view()),
    path('logout/', views.LogoutView.as_view()),
    path('me/', views.MeView.as_view()),
]
