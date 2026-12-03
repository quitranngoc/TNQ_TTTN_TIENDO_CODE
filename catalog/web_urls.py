from django.urls import path

from .web_views import (
    TicketDetailView,
    TicketListView,
    ticket_add_comment_view,
    ticket_create_view,
    ticket_update_workflow_view,
    ticket_upload_attachment_view,
)

app_name = "tickets"

urlpatterns = [
    path("", TicketListView.as_view(), name="list"),
    path("new/", ticket_create_view, name="create"),
    path("<int:pk>/", TicketDetailView.as_view(), name="detail"),
    path("<int:pk>/comments/", ticket_add_comment_view, name="add-comment"),
    path("<int:pk>/attachments/", ticket_upload_attachment_view, name="upload-attachment"),
    path("<int:pk>/workflow/", ticket_update_workflow_view, name="update-workflow"),
]
