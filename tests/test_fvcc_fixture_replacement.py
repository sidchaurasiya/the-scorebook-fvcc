import pandas as pd
import pytest
from scripts.replace_fvcc_verified_fixtures import install_from_accepted,replace_projection

def test_replace_and_replay_same_blob(tmp_path):
    p=tmp_path/'accepted.csv'
    old=pd.DataFrame([{'fixture':'one','player':'x','credit':2},{'fixture':'two','player':'x','credit':3}])
    before=old.iloc[[0]]
    after=before.assign(credit=4)
    result=replace_projection(old,before,after,['fixture','player'],['credit'])
    assert result.credit.tolist()==[4,3]
    first=old.to_csv(index=False).encode()
    following=result.to_csv(index=False).encode()
    p.write_bytes(first)
    assert install_from_accepted(p,first,following)
    assert not install_from_accepted(p,first,following)
    p.write_bytes(b'intervening edit')
    with pytest.raises(ValueError,match='Intervening'):install_from_accepted(p,first,following)

def test_conflicting_old_or_duplicate_identity_fails():
    old=pd.DataFrame([{'player':'p','balls':12}]);after=old.assign(balls=10)
    with pytest.raises(ValueError,match='diverges'):replace_projection(old,old.assign(balls=11),after,['player'],['balls'])
    with pytest.raises(ValueError,match='Ambiguous'):replace_projection(old,pd.concat([old,old]),after,['player'],['balls'])
