from django.urls import path, register_converter

from . import views
from .converters import ProspectTypeConverter

app_name = "prospects"

register_converter(ProspectTypeConverter, "ptype")

urlpatterns = [
    # Type selection (landing page)
    path("", views.TypeSelectView.as_view(), name="type_select"),

    # Utility pages
    path("my/", views.MyProspectsView.as_view(), name="my_prospects"),
    path("calendar/", views.ProspectCaseCalendarView.as_view(), name="calendar"),

    # Detail & actions
    path("detail/<int:pk>/", views.ProspectDetailView.as_view(), name="detail"),
    path("detail/<int:pk>/assign/", views.AssignProspectView.as_view(), name="assign"),
    path("detail/<int:pk>/delete/", views.ProspectDeleteView.as_view(), name="delete"),
    path("detail/<int:pk>/notes/add/", views.ProspectNoteCreateView.as_view(), name="note_add"),
    path("detail/<int:pk>/research/", views.ResearchUpdateView.as_view(), name="research"),
    path("detail/<int:pk>/transition/", views.WorkflowTransitionView.as_view(), name="transition"),
    path("detail/<int:pk>/history/", views.ProspectHistoryView.as_view(), name="history"),
    path("detail/<int:pk>/autodialer/", views.ProspectAutodialerView.as_view(), name="autodialer"),
    path("detail/<int:pk>/email/", views.ProspectEmailView.as_view(), name="email"),

    # Digital Folder (documents)
    path("detail/<int:pk>/documents/v2/list/", views.prospect_documents_list_v2, name="documents_list_v2"),
    path("detail/<int:pk>/documents/upload/", views.prospect_documents_upload, name="documents_upload"),
    path("detail/<int:pk>/documents/delete/", views.prospect_documents_delete, name="documents_delete"),
    path("detail/<int:pk>/documents/<int:doc_pk>/download/", views.prospect_document_download, name="document_download"),
    path("detail/<int:pk>/tdm-documents/<int:tdm_doc_pk>/open/", views.prospect_tdm_document_open, name="tdm_document_open"),
    path("detail/<int:pk>/documents/<int:doc_pk>/notes/add/", views.prospect_document_add_note, name="document_note_add"),
    path("detail/<int:pk>/documents/<int:doc_pk>/notes/<int:note_pk>/delete/", views.prospect_document_delete_note, name="document_note_delete"),
    # Dedicated Digital Folder V2 page
    path("detail/<int:pk>/documents/v2/", views.ProspectDocumentsPageV2View.as_view(), name="documents_page_v2"),

    # TDM on-demand sync
    path("detail/<int:pk>/tdm-sync/", views.prospect_tdm_sync, name="tdm_sync"),
    path("detail/<int:pk>/tdm-sync/status/", views.prospect_tdm_sync_status, name="tdm_sync_status"),
    path("detail/<int:pk>/tdm-docs/fragment/", views.prospect_tdm_docs_fragment, name="tdm_docs_fragment"),
    # TDM per-document view (no DB write)
    path("detail/<int:pk>/tdm-documents/<int:tdm_doc_pk>/view/trigger/", views.prospect_tdm_doc_view_trigger, name="tdm_doc_view_trigger"),
    path("detail/<int:pk>/tdm-documents/<int:tdm_doc_pk>/view/status/", views.prospect_tdm_doc_view_status, name="tdm_doc_view_status"),
    path("detail/<int:pk>/tdm-documents/<int:tdm_doc_pk>/view/file/", views.prospect_tdm_doc_view_file, name="tdm_doc_view_file"),
    # TDM per-document download (saves to DB)
    path("detail/<int:pk>/tdm-documents/<int:tdm_doc_pk>/download/trigger/", views.prospect_tdm_doc_download_trigger, name="tdm_doc_download_trigger"),
    path("detail/<int:pk>/tdm-documents/<int:tdm_doc_pk>/download/status/", views.prospect_tdm_doc_download_status, name="tdm_doc_download_status"),

    # Navigation flow: type → state → county → list
    path("browse/<ptype:prospect_type>/", views.StateSelectView.as_view(), name="state_select"),
    path("browse/all/", views.ProspectListView.as_view(), name="list_all"),
    path("browse/<ptype:prospect_type>/all/", views.ProspectListView.as_view(), name="list_by_type"),
    path("browse/<ptype:prospect_type>/<str:state>/", views.CountySelectView.as_view(), name="county_select"),
    path("browse/<ptype:prospect_type>/<str:state>/<slug:county>/", views.ProspectListView.as_view(), name="list"),
]
