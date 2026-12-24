from walkasjesus_app.models.media_review import MediaReviewRequest, MobileMediaSubmission


def exportable_media(queryset):
    unapproved = MobileMediaSubmission.objects.filter(
        review__status__in=(MediaReviewRequest.STATUS_PENDING, MediaReviewRequest.STATUS_REJECTED),
        review__resource__is_public=False,
    ).values('review__resource_id')
    return queryset.exclude(pk__in=unapproved)
