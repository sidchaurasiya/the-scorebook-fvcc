"""Reconcile frozen FVCC replacement projections against an immutable accepted partition."""
from pathlib import Path
import os
import tempfile
from decimal import Decimal,InvalidOperation
import pandas as pd


def equivalent(left,right):
    def normalized(value):
        if pd.isna(value) or str(value) in ('','nan','None','NaT'):
            return None
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return str(value)
    a,b=normalized(left),normalized(right)
    if isinstance(a,Decimal) and isinstance(b,Decimal):
        return abs(a-b)<Decimal('0.00000001')
    return a==b


def replace_projection(accepted, before, after, keys, fields, additive=(), *, only_ids=None):
    """Patch each verified old contribution once. Unrelated cells and missing coverage survive."""
    fields=list(fields); stable=accepted.fillna('').to_dict('records')
    key=lambda row:tuple(str(row.get(k,'')) for k in keys)
    def index(frame):
        table={}
        for row in frame.fillna('').to_dict('records'):
            if only_ids is not None and row.get('canonical_player_id') not in only_ids:continue
            k=key(row)
            if k in table:raise ValueError('Ambiguous source projection key: '+str(keys))
            table[k]=row
        return table
    old,new=index(before),index(after)
    changed={k for k in old.keys()|new.keys() if k not in old or k not in new or any(not equivalent(old[k].get(f,''),new[k].get(f,'')) for f in fields)}
    if not changed:return accepted.copy()
    relevant=[key(row) for row in stable if key(row) in changed]
    if len(relevant)!=len(set(relevant)):raise ValueError('Ambiguous accepted row')
    final=[];seen=set()
    for row in stable:
        k=key(row)
        if k not in changed:
            final.append(row);continue
        seen.add(k)
        a,b=old.get(k),new.get(k)
        if a is None and b is not None and not additive:
            if all(equivalent(row.get(f,''),b.get(f,'')) for f in fields):
                final.append(row);continue
            raise ValueError('Incoming row collides with existing projection')
        if b is None and not additive:
            if not all(equivalent(row.get(f,''),a.get(f,'')) for f in fields):raise ValueError('Cannot retire an unverified row')
            continue
        for f in fields:
            av=a.get(f,'') if a else ''
            bv=b.get(f,'') if b else ''
            if equivalent(av,bv):continue
            if f in additive:
                if row.get(f,'')=='':raise ValueError('Unknown accepted counter: '+f)
                value=Decimal(str(row[f]))+Decimal(str(bv or 0))-Decimal(str(av or 0))
                if value<0:raise ValueError('Negative adjusted counter: '+f)
                row[f]=str(value)
            elif equivalent(row.get(f,''),av):
                row[f]=bv
            else:raise ValueError('Accepted value diverges from reconstructed contribution: '+f)
        final.append(row)
    for k in sorted(changed-seen):
        if k in old and k in new:raise ValueError('Missing accepted contributor')
        if k in new:final.append({col:new[k].get(col,'') for col in accepted.columns})
        elif k in old:raise ValueError('Missing removal baseline')
    return pd.DataFrame(final,columns=accepted.columns)

def install_from_accepted(path, accepted, projected):
    """Replace an accepted file or confirm an earlier identical replay.

    Writers operate in an isolated candidate checkout. A partial run can be
    retried from the same immutable base and frozen source receipts.
    """
    current = Path(path).read_bytes()
    if current == projected:
        return False
    if current != accepted:
        raise ValueError("Intervening edit outside the verified baseline")
    with tempfile.NamedTemporaryFile(dir=Path(path).parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(projected)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return True
