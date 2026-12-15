import math


class ActionVerifier:

    def verify_position(
        self,
        expected,
        actual,
        tolerance=3
    ):

        distance = math.hypot(
            expected[0] - actual[0],
            expected[1] - actual[1]
        )

        return {
            "success": distance <= tolerance,
            "expected": list(expected),
            "actual": list(actual),
            "error": round(distance, 3)
        }


if __name__ == "__main__":

    verifier = ActionVerifier()

    print(
        verifier.verify_position(
            (100, 100),
            (101, 101)
        )
    )

    print(
        verifier.verify_position(
            (100, 100),
            (120, 110)
        )
    )
