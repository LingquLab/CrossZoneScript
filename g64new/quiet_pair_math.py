"""Exact signed differences, evaluated on one source/destination pair at a time."""
def decompose(primary,secondary,previous_primary=None,previous_secondary=None):
    for span in (primary,secondary):
        assert span['put_begin']<=span['put_end']<=span['quiet_end']
    row=dict(delta_quiet_end_ns=primary['quiet_end']-secondary['quiet_end'],
        delta_put_begin_ns=primary['put_begin']-secondary['put_begin'],
        delta_put_duration_ns=(primary['put_end']-primary['put_begin'])-(secondary['put_end']-secondary['put_begin']),
        delta_post_put_to_quiet_ns=(primary['quiet_end']-primary['put_end'])-(secondary['quiet_end']-secondary['put_end']))
    assert row['delta_quiet_end_ns']==row['delta_put_begin_ns']+row['delta_put_duration_ns']+row['delta_post_put_to_quiet_ns']
    if previous_primary is None and previous_secondary is None:return row
    assert previous_primary is not None and previous_secondary is not None,'never replace absent CQ with zero'
    assert previous_primary<=primary['put_begin'] and previous_secondary<=secondary['put_begin']
    row['delta_g2_quiet_end_ns']=previous_primary-previous_secondary
    row['delta_g2_to_g3_gap_ns']=(primary['put_begin']-previous_primary)-(secondary['put_begin']-previous_secondary)
    assert row['delta_put_begin_ns']==row['delta_g2_quiet_end_ns']+row['delta_g2_to_g3_gap_ns']
    return row
