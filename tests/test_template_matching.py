import cv2
import numpy as np

from perception.template_matcher import TemplateMatcher


image = np.full(
    (400, 600, 3),
    255,
    dtype=np.uint8
)

cv2.circle(
    image, (220, 170), 15, (0, 0, 0), 3
)

cv2.line(
    image, (231, 181), (245, 195), (0, 0, 0), 3
)

template = image[145:205, 195:255].copy()

result = TemplateMatcher().find(image, template)

print("Template match:", result)

assert result is not None
assert result["bbox"][:2] == [195, 145]

print("Template matching test passed")
