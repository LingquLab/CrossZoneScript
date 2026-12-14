"""Prepare B32+C32 using existing full-toolkit Pod-B containers and isolated deps."""
import prepare
import mixed_config as cfg

if __name__=='__main__':
    prepare.TARGET_HOSTS=cfg.GROUPS['B32']+cfg.GROUPS['C32']
    raise SystemExit(prepare.main())
