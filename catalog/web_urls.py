from django.urls import path

from .web_views import (
    TicketDetailView,
    TicketListView,
    ticket_add_comment_view,
    ticket_create_view,
    ticket_delete_attachment_view,
    ticket_delete_comment_view,
    ticket_delete_view,
    ticket_download_attachment_view,
    ticket_edit_view,
    ticket_update_workflow_view,
    ticket_upload_attachment_view,
)

app_name = "tickets"

urlpatterns = [
    path("", TicketListView.as_view(), name="list"),
    path("new/", ticket_create_view, name="create"),
    path("<uuid:pk>/", TicketDetailView.as_view(), name="detail"),
    path("<uuid:pk>/edit/", ticket_edit_view, name="edit"),
    path("<uuid:pk>/delete/", ticket_delete_view, name="delete"),
    path("<uuid:pk>/comments/", ticket_add_comment_view, name="add-comment"),
    path(
        "<uuid:pk>/comments/<uuid:comment_id>/delete/",
        ticket_delete_comment_view,
        name="delete-comment",
    ),
    path("<uuid:pk>/attachments/", ticket_upload_attachment_view, name="upload-attachment"),
    path(
        "<uuid:pk>/attachments/<uuid:attachment_id>/download/",
        ticket_download_attachment_view,
        name="download-attachment",
    ),
    path(
        "<uuid:pk>/attachments/<uuid:attachment_id>/delete/",
        ticket_delete_attachment_view,
        name="delete-attachment",
    ),
    path("<uuid:pk>/workflow/", ticket_update_workflow_view, name="update-workflow"),
]
