from services import cmu_gpt as H

def test_unicode_and_modes():
    p=H.payload("gpt","हिंदी में समझाओ",["Official score 123"])
    assert H.valid_answer(p,{"answer":"यह दर्ज स्कोर है।","refs":[0],"knowledge":"recorded"})
    assert not H.valid_answer(p,{"answer":"x","refs":[5],"knowledge":"recorded"})
    assert not H.valid_answer(p,{"answer":"x","refs":[True],"knowledge":"recorded"})
    assert not H.valid_answer(p,{"answer":"<script>","refs":[],"knowledge":"general"})

def test_audience_boundary():
    import pytest
    for m in H.OWNER|H.ADMIN:
        with pytest.raises(ValueError):
            H.payload(m,"review",[])

def test_general_question_not_forced_into_fake_statistics():
    p=H.payload("gpt","Почему небо голубое?",[])
    assert H.valid_answer(p,{"answer":"Рассеяние света.","refs":[],"knowledge":"general"})
    assert not H.valid_answer(p,{"answer":"Рассеяние света.","refs":[],"knowledge":"recorded"})
