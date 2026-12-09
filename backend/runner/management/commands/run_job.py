from django.core.management.base import BaseCommand

from runner import service


class Command(BaseCommand):
    help = "Run one background job (started by the web app); progress is kept on its row."

    def add_arguments(self, parser):
        parser.add_argument("job_id", type=int)

    def handle(self, *args, **opts):
        service.run(opts["job_id"])
