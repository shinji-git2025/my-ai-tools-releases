import pytest
from engine import Engine,validate,name_for,natural

def test_swap_undo(tmp_path):
 a=tmp_path/'a.pdf';b=tmp_path/'b.pdf';a.write_text('A');b.write_text('B');e=Engine(tmp_path/'logs');e.run([(a,b),(b,a)]);assert a.read_text()=='B';Engine(tmp_path/'logs').undo();assert a.read_text()=='A'
@pytest.mark.parametrize('name',['CON.pdf','a?.pdf','a.','NUL.txt'])
def test_invalid(tmp_path,name):
 a=tmp_path/'a';a.touch()
 with pytest.raises(ValueError):validate([(a,tmp_path/name)])
def test_collision(tmp_path):
 a=tmp_path/'a';b=tmp_path/'b';a.touch();b.touch()
 with pytest.raises(ValueError):validate([(a,b)])
def test_number(tmp_path):
 assert name_for(tmp_path/'日本.pdf',2,dict(mode='全面変更',a='資料',number=True,start=5,step=2,digits=3,sep='_',front=False,keep=True))=='資料_009.pdf'
def test_natural():assert sorted(['f10','f2'],key=natural)==['f2','f10']
