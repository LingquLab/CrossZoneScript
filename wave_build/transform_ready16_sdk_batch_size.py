"""Change only SDK aggregate capacity; retain wave-tail submission and SO marker."""
def instrument(source):return source
def instrument_transport(source):
 old='constexpr uint32_t kBatch=32,kUrmaScratch=kBatch*64,kCreditScratch=kUrmaScratch;'
 assert MODE in ('batch16','batch64')
 batch=16 if MODE=='batch16' else 64
 assert source.count(old)==1
 return source.replace(old,old.replace('kBatch=32','kBatch='+str(batch)))
