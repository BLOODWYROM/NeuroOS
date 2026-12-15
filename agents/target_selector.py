from difflib import SequenceMatcher


class TargetSelector:

    def select(self, state, target):

        target = target.strip().casefold()

        if not target:
            return None

        candidates = []

        for element in state["elements"]:

            label = element.get("label", "")

            if label.strip():

                candidates.append({
                    "label": label,
                    "center": element["center"]
                })

        for word in state["unmatched_text"]:

            candidates.append({
                "label": word["text"],
                "center": word["center"]
            })

        ranked = []

        for candidate in candidates:

            score = SequenceMatcher(
                None,
                target,
                candidate["label"].strip().casefold()
            ).ratio()

            ranked.append({
                **candidate,
                "similarity": score
            })

        ranked.sort(
            key=lambda item: item["similarity"],
            reverse=True
        )

        if not ranked:
            return None

        best = ranked[0]

        if best["similarity"] < 0.85:
            return None

        if len(ranked) > 1:

            difference = (
                best["similarity"] -
                ranked[1]["similarity"]
            )

            if difference < 0.10:
                return None

        return best


if __name__ == "__main__":

    state = {
        "elements": [
            {
                "label": "Settings",
                "center": [400, 200]
            },
            {
                "label": "Terminal",
                "center": [600, 300]
            }
        ],
        "unmatched_text": []
    }

    selector = TargetSelector()

    result = selector.select(state, "Settings")

    print(result)

    assert result["center"] == [400, 200]

    print("Target selection test passed")
