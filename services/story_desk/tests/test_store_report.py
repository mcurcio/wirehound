"""The store eval's report: what a person reads before trusting a guide, a model or a finder."""

from primitives.fingerprint import Fingerprint
from sameness.seeds import SeedCase
from sameness.version import VersionFingerprint
from story_desk.app.store_eval import Measured
from story_desk.app.store_report import report

FINDER = Fingerprint("sha256:" + "f" * 64)
VERSION = VersionFingerprint(Fingerprint("sha256:" + "a" * 64))


def measured(
    case_id: str, label: str, answer: str, *, found: bool = True, aliases: bool = False, calls: int = 2, seconds: float
) -> Measured:
    case = SeedCase.model_validate(
        {
            "id": case_id,
            "label": label,
            "aliases": aliases,
            "first": {"title": "A", "text": "a", "link": f"https://example.com/{case_id}/1"},
            "second": {"title": "B", "text": "b", "link": f"https://example.com/{case_id}/2"},
        }
    )
    return Measured(case=case, answer=answer, found_first=found, model_calls=calls, seconds=seconds)


def test_the_report_tells_news_lost_apart_from_news_repeated_and_lists_every_case_by_id() -> None:
    told = report(
        [
            measured("g-same-right", "same", "same", seconds=1.0),
            measured("f-follows-joined", "follows", "same", seconds=1.5),
            measured("e-same-split", "same", "new", found=False, aliases=True, seconds=0.5),
            measured("d-follows-judged-new", "follows", "new", seconds=1.0),
            measured("c-new-judged-follows", "new", "follows", calls=4, seconds=2.0),
            measured("b-new-joined-another", "new", "same as g-same-right", aliases=True, seconds=1.0),
            measured("a-same-follows-another", "same", "follows g-same-right", found=False, seconds=0.5),
        ],
        judge_model="judge-1",
        embed_model="embed-1",
        finder=FINDER,
        version=VERSION,
    )

    assert told == "\n".join(
        [
            f"judge judge-1, embeddings embed-1, finder {FINDER}, version {VERSION}, 7 cases",
            "wrong join   f-follows-joined: follows, judged same",
            "wrong join   b-new-joined-another: new, judged same as g-same-right",
            "wrong split  e-same-split: same, judged new",
            "wrong split  a-same-follows-another: same, judged follows g-same-right",
            "2 wrong joins (news lost), 2 wrong splits (news repeated)",
            "the first's story among the second's candidates: 5 of 7 cases, 1 of 2 aliases cases",
            "per item: 2.3 model calls (most 4), 1.07 seconds (most 2.00)",
            "",
            "found  label    answer       calls  seconds  case",
            "no     same     follows g-same-right      2     0.50  a-same-follows-another",
            "yes    new      same as g-same-right      2     1.00  b-new-joined-another",
            "yes    new      follows          4     2.00  c-new-judged-follows",
            "yes    follows  new              2     1.00  d-follows-judged-new",
            "no     same     new              2     0.50  e-same-split",
            "yes    follows  same             2     1.50  f-follows-joined",
            "yes    same     same             2     1.00  g-same-right",
        ]
    )


def test_an_empty_run_still_reports() -> None:
    told = report([], judge_model="judge-1", embed_model="embed-1", finder=FINDER, version=VERSION)
    assert told.splitlines()[1:4] == [
        "0 wrong joins (news lost), 0 wrong splits (news repeated)",
        "the first's story among the second's candidates: 0 of 0 cases, 0 of 0 aliases cases",
        "per item: 0.0 model calls (most 0), 0.00 seconds (most 0.00)",
    ]
