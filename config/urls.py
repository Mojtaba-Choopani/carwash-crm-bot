from django.urls import path

from accounts import views

urlpatterns = [
    path("", views.login, name="login"),
    path("welcome/", views.welcome, name="welcome"),
    path("owner/washes/", views.owner_wash_dashboard, name="owner_washes"),
    path("owner/washes/<int:pk>/", views.owner_wash_dashboard, name="owner_wash_dashboard"),
    path("owner/washes/<int:pk>/status/", views.wash_status, name="wash_status"),
    path("owner/washes/<int:pk>/qr/", views.wash_qr, name="wash_qr"),
    path("owner/washes/<int:pk>/qr.svg", views.wash_qr_svg, name="wash_qr_svg"),
    path("scan/<str:token>/", views.qr_scan, name="qr_scan"),
    path("scan/session/<uuid:scan_id>/", views.qr_destination, name="qr_destination"),
    path("owner/washes/<int:pk>/admins/invite/", views.admin_invitation, name="admin_invitation"),
    path("invite/admin/<str:token>/", views.admin_application, name="admin_application"),
    path("owner/washes/<int:pk>/admins/", views.admin_list, name="admin_list"),
    path("owner/washes/<int:pk>/admins/<int:admin_id>/status/", views.admin_status, name="admin_status"),
    path("owner/washes/<int:pk>/admins/requests/", views.admin_requests, name="admin_requests"),
    path("owner/washes/<int:pk>/admins/requests/<int:request_id>/", views.admin_review, name="admin_review"),
    path("wash-admin/", views.admin_dashboard, name="admin_dashboard"),
    path("wash-admin/<int:pk>/", views.admin_dashboard, name="admin_home"),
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
