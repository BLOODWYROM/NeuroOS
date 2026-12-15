def calculate_iou(box_a, box_b):

    ax, ay, aw, ah = box_a
    bx, by, bw, bh = box_b

    x1 = max(ax, bx)
    y1 = max(ay, by)

    x2 = min(ax + aw, bx + bw)
    y2 = min(ay + ah, by + bh)

    intersection = (
        max(0, x2 - x1) *
        max(0, y2 - y1)
    )

    area_a = aw * ah
    area_b = bw * bh

    union = area_a + area_b - intersection

    if union <= 0:
        return 0.0

    return intersection / union


def non_max_suppression(
    detections,
    threshold=0.5
):

    remaining = sorted(
        detections,
        key=lambda item: item["score"],
        reverse=True
    )

    selected = []

    while remaining:

        best = remaining.pop(0)

        selected.append(best)

        remaining = [
            item for item in remaining
            if calculate_iou(
                best["bbox"],
                item["bbox"]
            ) <= threshold
        ]

    return selected


if __name__ == "__main__":

    box_a = [100, 100, 80, 40]
    box_b = [110, 100, 80, 40]

    print("IoU:", calculate_iou(box_a, box_b))

    assert calculate_iou(box_a, box_a) == 1.0

    assert calculate_iou(
        box_a, [500, 500, 20, 20]
    ) == 0.0

    print("Geometry tests passed")
