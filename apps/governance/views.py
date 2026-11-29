from django.contrib.admin.views.decorators import staff_member_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from apps.core.controls import Denied

from .models import ActionProposal
from .services import execute_synthetic, review


@staff_member_required
@require_POST
@csrf_protect
def decide(request, pk, verb):
    p = get_object_or_404(ActionProposal, pk=pk)
    try:
        if verb == "execute":
            execute_synthetic(request.user, p)
        else:
            review(request.user, p, verb)
    except Denied as exc:
        return JsonResponse({"code": str(exc)}, status=409)
    return JsonResponse(
        {"id": str(pk), "state": ActionProposal.objects.get(pk=pk).state}
    )
