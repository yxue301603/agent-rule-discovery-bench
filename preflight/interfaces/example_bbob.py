"""Only for comparing the callback with the recorded COCO reference. Never part of a task prompt."""
from scipy.optimize import fmin as reference


def fmin(fun, x0):
    return reference(fun, x0, disp=False)
