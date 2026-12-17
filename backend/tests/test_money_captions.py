import copy
import json
from pathlib import Path

import pytest
from backend.app.services.money_captions import group_money_captions
from backend.app.services.exports import build_ass_document
from backend.tests.test_export_command import timeline

CASES = json.loads((Path(__file__).parents[2] / 'frontend/src/test/money-caption-cases.json').read_text(encoding='utf-8'))

@pytest.mark.parametrize('case', CASES, ids=lambda c:c['name'])
def test_money_display_matches_shared_browser_cases(case):
    words=[dict(id=str(i),text=text,originalText=case.get('originals',case['texts'])[i],start=i*(.22+case.get('gap',0)),end=i*(.22+case.get('gap',0))+.2,lineBreakAfter=False,speaker=case.get('speakers',[None]*len(case['texts']))[i]) for i,text in enumerate(case['texts'])]
    before=copy.deepcopy(words)
    grouped=group_money_captions(words,case.get('cuts',[]))
    assert [w['text'] for w in grouped]==case['expected']
    assert words==before
    assert group_money_captions(grouped,case.get('cuts',[]))==grouped
    if len(grouped)==1:
        assert grouped[0]['start']==words[0]['start'] and grouped[0]['end']==words[-1]['end']

def test_one_word_export_holds_complete_price_for_both_spoken_parts():
    t=timeline()
    t['cuts']=[]
    t['captions']['style']['maxWordsPerCard']=1
    t['captions']['words']=[dict(id='a',text='£65',originalText='£65',start=12,end=12.4),dict(id='b',text=',500',originalText=',500',start=12.42,end=13)]
    before=copy.deepcopy(t)
    ass=build_ass_document(t)
    events=[e for e in ass.splitlines() if e.startswith('Dialogue:')]
    assert events and all('£65,500' in e for e in events)
    assert '0:00:00.00,0:00:01.00' in ass
    assert t==before
