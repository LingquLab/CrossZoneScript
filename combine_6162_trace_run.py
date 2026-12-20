"""Collect the repaired observer on the now-authorized .61/.62 pair."""
import sys
import combine_6364_trace_run as tracing

sys.exit(tracing.main(hosts=('7.248.102.61','7.248.102.62')))
