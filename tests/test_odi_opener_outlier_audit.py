from tools.audit_odi_opener_outliers import audit, summarize, trial


def test_score_bands_do_not_double_count_centuries():
    sample = [(0, 1, True), (52, 74, True), (100, 145, False)]
    out = summarize(sample)
    assert out["innings"] == 3
    assert (out["50_to_99"], out["100_plus"], out["dismissals"]) == (1, 1, 2)
    assert out["max"] == 100


def test_live_odi_synthetic_trial_is_seeded_and_has_two_rating_arms():
    assert trial(25719, 55) == trial(25719, 55)
    data = audit(samples=2, seed=25719, workers=1)
    assert set(data["by_batting_rating"]) == {55, 85}
    for arm in data["by_batting_rating"].values():
        assert arm["innings"] == 2
        assert 0 < arm["mean_balls"] <= 300
        assert arm["50_to_99"] + arm["100_plus"] <= 2
