import re

from django.conf import settings
from django.conf.urls.static import static
from django.core.exceptions import PermissionDenied
from django.core.files.storage import default_storage
from django.urls import include, path, re_path
from django.views.static import serve
from django.views.generic.base import TemplateView

from . import attachment_views, logbook_views, markdown_views, asset_views, views
from .dissolve_views import DissolveLocationView
from .help_views import HelpView
from .problem_reports import ProblemReportView
from .location_overview_views import (
    LocationDescriptionUpdateView, LocationDimensionsUpdateView, LocationOverviewUpdateView, LocationPurposeUpdateView,
    LocationResponsibilityUpdateView,
)
from .numbered_location_views import (
    ContainerActivateView, ContainerCreateView, NumberedLocationCreateView, SublocationAddView, SublocationPurposeView,
)
from .quick_item_views import QuickItemCreateView, QuickItemDeleteView, QuickItemPhotoView, QuickItemUpdateView
from .stock_change_views import StockChangeView


urlpatterns = [
    path("", views.SearchView.as_view(), name="index"),
    path("location/dissolve/<int:pk>", DissolveLocationView.as_view(), name="location_dissolve"),
    path("location/move-here/<int:pk>", views.LocationsMoveHereView.as_view(), name="locations_move_here"),
    path("location/<int:pk>/rows/<slug:part>/", views.location_rows, name="location_rows"),
    path("location/<int:pk>/overview/", LocationOverviewUpdateView.as_view(), name="location_overview_update"),
    path("location/<int:pk>/purpose/", LocationPurposeUpdateView.as_view(), name="location_purpose_update"),
    path("location/<int:pk>/responsibility/", LocationResponsibilityUpdateView.as_view(),
         name="location_responsibility_update"),
    path("location/<int:pk>/description/", LocationDescriptionUpdateView.as_view(), name="location_description_update"),
    path("location/<int:pk>/dimensions/", LocationDimensionsUpdateView.as_view(), name="location_dimensions_update"),
    path("location/<int:pk>/new-shelf/", NumberedLocationCreateView.as_view(), name="numbered_location_create"),
    path("location/<int:pk>/new-container/", ContainerCreateView.as_view(), name="container_create"),
    path("location/<int:pk>/activate/", ContainerActivateView.as_view(), name="container_activate"),
    path("location/<int:pk>/add-sublocations/", SublocationAddView.as_view(), name="sublocation_add"),
    path("location/<int:pk>/sublocation-purposes/", SublocationPurposeView.as_view(), name="sublocation_purposes"),
    path("location/<int:pk>/quick-items/", QuickItemCreateView.as_view(), name="quick_item_create"),
    path("quick-items/<int:pk>/", QuickItemUpdateView.as_view(), name="quick_item_update"),
    path("quick-items/<int:pk>/delete/", QuickItemDeleteView.as_view(), name="quick_item_delete"),
    path("quick-items/<int:pk>/photo/", QuickItemPhotoView.as_view(), name="quick_item_set_photo"),
    path("stock/<int:pk>/change/", StockChangeView.as_view(), name="stock_change"),
    path("location/move/<int:pk>", views.LocationMoveView.as_view(), name="location_move"),
    path("location/<int:pk>/info/", views.LocationInfoView.as_view(), name="location_info"),
    path("location/", views.LocationTreeView.as_view(), name="index_locations"),
    path("location/structure/", views.StructureOverviewView.as_view(), name="structure_overview"),
    path("location/lookup", attachment_views.location_lookup, name="location_lookup"),
    # A location's page by its code (docs/locations.md); after the fixed paths above (Location._validate_codes keeps
    # codes from equalling them).
    path("location/<str:code>", views.DetailLocationView.as_view(), name="view_location"),
    # The earlier addresses, kept for what links to them: every label printed before has /loc/<pk>/<code> in its QR
    # code. Each goes on to the new one.
    path("loc/<int:pk>/<str:code>", views.legacy_location, name="view_location_legacy"),
    path("loc/<int:pk>", views.legacy_location, name="view_location_legacy_pk"),
    path("loc/", views.LegacyRedirectView.as_view(pattern_name="index_locations"), name="legacy_index_locations"),
    path("loc/structure/", views.LegacyRedirectView.as_view(pattern_name="structure_overview"),
         name="legacy_structure_overview"),
    path("inventory/print/", views.PrintableInventoryView.as_view(), name="print_inventory"),
    path("item/create", views.CreateItemView.as_view(), name="create_item"),
    path("item/", views.ItemTreeView.as_view(), name="index_items"),
    path("item/rows/", views.item_tree_rows, name="item_tree_rows"),
    path("item/<int:pk>", views.DetailItemView.as_view(), name="view_item"),
    path("item/<int:pk>/update", views.UpdateItemView.as_view(), name="update_item"),
    path("item/<int:pk>/serialize", asset_views.SerializeItemView.as_view(), name="serialize_item"),
    path("item/file/<int:pk>", views.ItemDocumentView.as_view(), name="item_file"),
    path("item/<int:pk>/photos/add", attachment_views.QuickPhotoView.as_view(), name="quick_item_photo"),
    path("item/<int:pk>/files/add", attachment_views.QuickFileView.as_view(), name="quick_item_file"),
    path("asset/<int:pk>/photos/add", attachment_views.QuickPhotoView.as_view(unique=True), name="quick_asset_photo"),
    path("asset/<int:pk>/files/add", attachment_views.QuickFileView.as_view(unique=True), name="quick_asset_file"),
    path("asset/<int:pk>/move", attachment_views.MoveAssetView.as_view(), name="move_asset"),
    path("markdown/images/upload", markdown_views.MarkdownImageUploadView.as_view(), name="markdown_image_upload"),
    path("asset/", asset_views.AssetListView.as_view(), name="assets"),
    path("asset/create", asset_views.CreateAssetView.as_view(), name="create_asset"),
    path("asset/create/item", asset_views.AssetItemStepView.as_view(), name="create_asset_item"),
    path("asset/<int:pk>", asset_views.DetailAssetView.as_view(), name="view_asset"),
    path("asset/<int:pk>/update", asset_views.UpdateAssetView.as_view(), name="update_asset"),
    path("asset/<int:pk>/notes", asset_views.AssetNotesUpdateView.as_view(), name="asset_notes_update"),
    path("asset/<int:pk>/responsibility", asset_views.AssetResponsibilityUpdateView.as_view(),
         name="asset_responsibility_update"),
    path("asset/<int:pk>/dispose", asset_views.DisposeAssetView.as_view(), name="dispose_asset"),
    path("item/serialized-autocomplete/", asset_views.SerializedItemAutocomplete.as_view(),
         name="serialized_item_autocomplete"),
    path("asset/<int:pk>/logbook/add", logbook_views.LogbookEntryCreateView.as_view(), name="add_logbook_entry"),
    path("logbook/file/<int:pk>", views.LogbookDocumentView.as_view(), name="logbook_file"),
    path("logbook/", logbook_views.LogbookView.as_view(), name="logbook"),
    path("asset/without-id-autocomplete/", asset_views.AssetWithoutIdAutocomplete.as_view(),
         name="asset_without_id_autocomplete"),
    path("user-autocomplete/", asset_views.UserAutocomplete.as_view(), name="user_autocomplete"),
    path("category/<int:pk>.json", views.category_json, name="category_json"),
    path("category/<int:pk>/", views.CategoryView.as_view(), name="view_category"),
    path("parent_location_autocomplete", views.ParentLocationAutocompleteView.as_view(), name="parent_location_autocomplete"),

    path("id/", include("inventory.label_ids.urls")),
    path("help/", HelpView.as_view(), name="help"),
    path("problem/", ProblemReportView.as_view(), name="problem_report"),
    path("robots.txt", TemplateView.as_view(template_name="inventory/robots.txt", content_type="text/plain")),
    path('location-autocomplete/', views.LocationAutocomplete.as_view(), name='location-autocomplete'),
]
urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)


def media(request, path):
    """Media files in development as nginx serves them (nginx.conf): attached documents only through the
    app, which checks internal ones. Missing ones come from MEDIA_REMOTE_URL (remote_media.py)."""
    if path.startswith("documents/"):
        raise PermissionDenied
    default_storage.exists(path)
    return serve(request, path, document_root=settings.MEDIA_ROOT)


if settings.DEBUG:
    urlpatterns += [re_path(rf"^{re.escape(settings.MEDIA_URL.lstrip('/'))}(?P<path>.*)$", media)]
