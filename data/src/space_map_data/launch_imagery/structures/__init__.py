"""What stands on the ground of a launch site, from lidar and mapped outlines.

A photo is taken from one side, so a tall roof lies beside its building and
hides the ground there. ``upright`` puts the roofs back and fills that ground
from other flights. ``survey`` holds what this needs for one block of the photo:
the heights, the buildings, and what each flight sees. ``site`` does the work on
all of them, and ``findings`` decides what they must agree on. ``frames`` says
from where and when a place was taken, ``unseamed`` the same for a flight whose
seams nobody publishes, and ``leans`` how each building leans there.

``tiles`` cuts the meshes, which wear the photo as the map shows it: those of
``buildings``, with the pictures of their ``walls``, and those of ``trees``.
They stand on the heights that the renderer moves its ground by (``terrain``).
"""
