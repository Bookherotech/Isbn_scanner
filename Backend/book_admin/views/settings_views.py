from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from authentication.permissions import IsAdminRole
from book_admin.models import ActivityLog, AppSettings
from book_admin.serializers import SettingsSerializer
from book_admin.services.activity_service import log_activity
from book_admin.services.genre_service import add_genre, delete_genre, genre_page, rename_genre
from integrations.shopify.genres import store_genres


class SettingsView(APIView):
    """GET   /api/admin/settings/  -> store name / domain / location, Shopify connection, stock-check interval, reminder delay
    PATCH /api/admin/settings/  {store_name?, store_domain?, store_location?, shopify_connected?, stock_poll_minutes?, reminder_after_hours?}
    """

    permission_classes = [IsAdminRole]

    def get(self, request):
        return Response(SettingsSerializer(AppSettings.load()).data)

    def patch(self, request):
        current = AppSettings.load()
        serializer = SettingsSerializer(current, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        changed = [f for f, v in serializer.validated_data.items() if getattr(current, f) != v]
        serializer.save()
        if changed:
            log_activity(action='Updated settings', kind=ActivityLog.Kind.SETTINGS, target='Settings', detail=', '.join(c.replace('_', ' ') for c in changed),
                         actor=request.user, result=ActivityLog.Result.INFO)
        return Response(serializer.data)


class GenreListView(APIView):
    """GET /api/admin/genres/ -> {genres, languages, source}: the store's genre tags for the dropdowns ('source': 'shopify' | 'default')."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        return Response(store_genres())


class GenreManageView(APIView):
    """GET  /api/admin/genres/manage/                -> the Genres page: the store's genres and categories (read only) and the added ones
    POST /api/admin/genres/manage/ {name, parent?, language?}  add a genre (no parent), a category under the genre with that
                                                             key, or with language: true a language (201)
    """

    permission_classes = [IsAdminRole]

    def get(self, request):
        return Response(genre_page())

    def post(self, request):
        add_genre(request.data.get('name'), request.data.get('parent'), request.user, language=request.data.get('language') is True)
        return Response(genre_page(), status=status.HTTP_201_CREATED)


class GenreManageDetailView(APIView):
    """PATCH  /api/admin/genres/manage/<id>/ {name}  rename an added genre, category or language
    DELETE /api/admin/genres/manage/<id>/         delete it (204)
    Only while no book uses it (409 {code: 'invalid_state'} otherwise). The store's own genres have no id: they cannot be changed.
    """

    permission_classes = [IsAdminRole]

    def patch(self, request, pk):
        rename_genre(pk, request.data.get('name'), request.user)
        return Response(genre_page())

    def delete(self, request, pk):
        delete_genre(pk, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)
