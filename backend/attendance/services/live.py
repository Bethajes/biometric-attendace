"""Live feeds, one group of listeners per organization.

A page joins the groups of the organizations that its user may see, so an event
never reaches another organization.
"""

import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

logger = logging.getLogger(__name__)

#: Listeners without a limit.
EVERYTHING = 'all'


def group_name(feed, organization_id):
    return f'{feed}.{EVERYTHING if organization_id is None else organization_id}'


def groups_for(feed, organizations):
    if organizations is None:
        return [group_name(feed, None)]
    return [group_name(feed, organization_id) for organization_id in sorted(organizations)]


def publish(feed, organization_id, message):
    """Send to the listeners of one organization and to those without a limit.

    A feed that fails must never undo the scan that it tells about.
    """
    try:
        layer = get_channel_layer()
        if layer is None:
            return
        for group in {group_name(feed, organization_id), group_name(feed, None)}:
            async_to_sync(layer.group_send)(group, message)
    except Exception:
        logger.exception('Could not send to the live feed %s', feed)
