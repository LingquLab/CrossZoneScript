// Read after the measurement window. 112 jobs fit in the non-wrapping ring.
inline void check_order(const RunConfig& cfg,unsigned shared,unsigned a,unsigned o) {
    auto* hdr=gmm_header_ptr(cfg);
    const unsigned n=48+shared;
    CHECK(hdr->job_tail.value==n*2 && n*2<=kGmmJobRingCap);
    unsigned count[2]={};
    bool seen[2][56]={};
    for(unsigned i=0;i<n*2;i++){
        const auto& job=hdr->jobs[i];
        unsigned b=uint32_t(job.words[1]),v=job.words[1]>>32;
        unsigned layer=(job.words[2]>>55)&3u,tiles=(job.words[2]>>41)&127u;
        CHECK(b<n && (layer==1 || layer==2));
        CHECK(tiles==(layer==1?a:o) && job.done_tiles.value==tiles);
        unsigned l=layer-1;
        CHECK(!seen[l][b]);seen[l][b]=true;
        if(b<shared) {CHECK(v==kNone);continue;}
        CHECK(v==(b-shared)/4 && v==count[l]/4);
        if(v>=6) CHECK(count[1]>=24);
        count[l]++;
    }
    CHECK(count[0]==48 && count[1]==48);
    for(unsigned s=0;s<3;s++) for(auto reg:{cfg.regions.w1_free,cfg.regions.w2_free})
        CHECK(*signal_ptr(cfg.workspace_base,reg,s)==4);
    for(unsigned b=0;b<n;b++) for(unsigned j=0;j<a;j++)
        CHECK(*signal_ptr(cfg.workspace_base,cfg.regions.act_ready,act_ready_flat_idx(b,j,a))==1);
}
