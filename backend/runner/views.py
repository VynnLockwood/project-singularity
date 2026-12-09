from django.db.models import Q
from django.http import JsonResponse

from accounts.api import endpoint, error

from . import service
from .models import Job


@endpoint("GET")
def job_detail(request, job_id):
    job = Job.objects.filter(pk=job_id).first()
    if job is None or not service.can_see(request.user, job):
        return error("not found", 404)
    return JsonResponse(service.view(job))


@endpoint("GET")
def jobs(request):
    qs = Job.objects.all()
    target = request.GET.get("target")
    if target:
        qs = qs.filter(target=target)
    if request.GET.get("live") == "1":
        qs = service._live(qs)
    if not request.user.can_approve:
        mine = Q(user=request.user)
        qs = qs.filter(mine | Q(kind__in=service.SHARED_KINDS)) if request.user.can_edit else qs.filter(mine)
    return JsonResponse({"jobs": [service.view(j) for j in qs[:20]]})
