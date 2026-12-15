from pathlib import Path
import whorder
def fan(h,n):
    out=whorder.ordered(h,'step')
    a=out.index('        for (int step = 1;')
    b=out.index('        return TILEXR_SUCCESS;',a)
    body="""        if (rankSize_ == 32 && sendSize == 1) {
            struct Sender {
                std::mutex lock;
                std::condition_variable ready;
                bool stopping = false;
                bool busy = false;
                const TileXRSockExchange *owner = nullptr;
                T *buf = nullptr;
                int begin = 0;
                int end = 0;
                int status = 0;
                std::thread thread;
                Sender() : thread([this]() {
                    std::unique_lock<std::mutex> guard(lock);
                    for (;;) {
                        ready.wait(guard, [this] { return stopping || busy; });
                        if (stopping) return;
                        guard.unlock();
                        int result = TILEXR_SUCCESS;
                        for (int i = begin; i < end; ++i) {
                            if (owner->Send(owner->clientFds_[i], buf, 32 * sizeof(T), 0) <= 0)
                                result = TILEXR_ERROR_INTERNAL;
                        }
                        guard.lock();
                        status = result;
                        busy = false;
                        ready.notify_one();
                    }
                }) {}
                ~Sender() {
                    { std::lock_guard<std::mutex> guard(lock); stopping = true; }
                    ready.notify_one();
                    thread.join();
                }
            };
            constexpr int lanes = LANES;
            static thread_local Sender senders[lanes-1];
            for (int k = 1; k < lanes; ++k) {
                auto &s = senders[k-1];
                std::lock_guard<std::mutex> guard(s.lock);
                s.owner = this;
                s.buf = recvBuf;
                s.begin = 32*k/lanes;
                s.end = 32*(k+1)/lanes;
                s.busy = true;
                s.ready.notify_one();
            }
            int result = TILEXR_SUCCESS;
            for (int i = 1; i < 32/lanes; ++i) {
                if (Send(clientFds_[i], recvBuf, 32 * sizeof(T), 0) <= 0) result = TILEXR_ERROR_INTERNAL;
            }
            for (auto &s : senders) {
                std::unique_lock<std::mutex> guard(s.lock);
                s.ready.wait(guard, [&s] { return !s.busy; });
                if (s.status != TILEXR_SUCCESS) result = s.status;
            }
            return result;
        }
""".replace('LANES',str(n))
    return '#include <thread>\n#include <mutex>\n#include <condition_variable>\n'+out[:a]+body+out[a:]
def main():
    s=Path(__file__).with_name('whcombined.py').read_text()
    s=s.replace("    tag=ns['main']()", "    ns.update(orders={'Fan2':2,'Fan4':4},ordered=fan)\n    tag=ns['main']()")
    s=s.replace("tag+'Interleave',tag+'FarFirst'","tag+'Fan2',tag+'Fan4','host-2f9260aaFinal'")
    exec(compile(s,'fan','exec'),dict(fan=fan,__file__=__file__,__name__='__main__'))
if __name__=='__main__':main()
