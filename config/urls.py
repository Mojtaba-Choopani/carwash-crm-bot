from django.urls import path

from accounts import views

urlpatterns = [
    path("", views.login, name="login"),
    path("welcome/", views.welcome, name="welcome"),
    path("owner/washes/", views.owner_wash_dashboard, name="owner_washes"),
    path("owner/washes/<int:pk>/", views.owner_wash_dashboard, name="owner_wash_dashboard"),
    path("marketer/", views.marketer_dashboard, name="marketer_dashboard"),
    path("marketer/apply/", views.marketer_application, name="marketer_application"),
    path("marketer/washes/", views.marketer_washes, name="marketer_washes"),
    path("marketer/washes/<int:pk>/edit/", views.marketer_wash_edit, name="marketer_wash_edit"),
    path("marketer/enrollments/", views.wash_enrollment_requests, name="wash_enrollment_requests"),
    path("marketer/enrollments/<int:pk>/", views.wash_enrollment_review, name="wash_enrollment_review"),
    path("invite/wash/<str:token>/", views.wash_invitation, name="wash_invitation"),
    path("messages/marketers/", views.marketer_requests, name="marketer_requests"),
    path("messages/marketers/<int:pk>/", views.marketer_review, name="marketer_review"),
    path("logout/", views.logout, name="logout"),
]
