"""What stands on the ground of a launch site, from lidar and mapped outlines.

A photo is taken from one side, so a tall roof lies beside its building and
hides the ground there. ``upright`` puts the roofs back and fills that ground
from other flights. ``survey`` holds what this needs: the heights, the
buildings, and what each flight sees. ``frames`` says from where and when a
place was taken, and ``leans`` how each building leans there.

``tiles`` cuts the meshes, which wear the photo as the map shows it: those of
``buildings``, with the pictures of their ``walls``, and those of ``trees``.
They stand on the heights that the renderer moves its ground by (``terrain``).
"""
