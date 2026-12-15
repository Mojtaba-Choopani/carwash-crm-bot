from django.urls import path

from accounts import views

urlpatterns = [
    path("", views.login, name="login"),
    path("welcome/", views.welcome, name="welcome"),
    path("marketer/apply/", views.marketer_application, name="marketer_application"),
    path("logout/", views.logout, name="logout"),
]
