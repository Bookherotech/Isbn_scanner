from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.generics import RetrieveDestroyAPIView
from rest_framework.response import Response

from book_admin.services.review_service import delete_submission
from staff_api.permissions import IsStaffRole
from staff_api.serializers import SubmissionSerializer
from staff_api.services import my_submissions


class SubmissionDetailView(RetrieveDestroyAPIView):
    """GET    /api/staff/submissions/<id>/ -> one of your own submissions (another staff member's gives 404).
    DELETE /api/staff/submissions/<id>/ -> 204: your own pending / waiting submission (scanned by mistake) is removed,
           so the admin never reviews it or sets its cover. 409 once an admin reviewed it."""

    permission_classes = [IsStaffRole]
    serializer_class = SubmissionSerializer

    def get_queryset(self):
        return my_submissions(self.request.user)

    def get_object(self):
        book = self.get_queryset().filter(pk=self.kwargs['pk']).first()
        if book is None:
            raise NotFound('This submission could not be found.')
        return book

    def destroy(self, request, *args, **kwargs):
        delete_submission(self.kwargs['pk'], request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)
