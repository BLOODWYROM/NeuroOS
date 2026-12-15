from perception.geometry import calculate_iou


def evaluate(predictions, ground_truth, threshold=0.5):

    matched = set()

    true_positives = 0

    predictions = sorted(
        predictions,
        key=lambda item: item.get("score", 0),
        reverse=True
    )

    for prediction in predictions:

        best_iou = 0
        best_index = None

        for index, truth in enumerate(ground_truth):

            if index in matched:
                continue

            iou = calculate_iou(
                prediction["bbox"],
                truth
            )

            if iou > best_iou:
                best_iou = iou
                best_index = index

        if (
            best_index is not None
            and best_iou >= threshold
        ):

            matched.add(best_index)

            true_positives += 1

    false_positives = len(predictions) - true_positives

    false_negatives = len(ground_truth) - true_positives

    precision = true_positives / max(
        true_positives + false_positives, 1
    )

    recall = true_positives / max(
        true_positives + false_negatives, 1
    )

    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall > 0
        else 0
    )

    return {
        "TP": true_positives,
        "FP": false_positives,
        "FN": false_negatives,
        "precision": precision,
        "recall": recall,
        "f1": f1
    }


if __name__ == "__main__":

    ground_truth = [
        [100, 100, 80, 40],
        [300, 100, 80, 40]
    ]

    predictions = [
        {"bbox": [100, 100, 80, 40], "score": 0.95},
        {"bbox": [102, 100, 80, 40], "score": 0.85},
        {"bbox": [500, 500, 30, 30], "score": 0.70}
    ]

    result = evaluate(predictions, ground_truth)

    print(result)

    assert result["TP"] == 1
    assert result["FP"] == 2
    assert result["FN"] == 1

    print("Evaluation tests passed")
