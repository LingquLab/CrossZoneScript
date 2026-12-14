"""回收本次镜像的残留进程，完成后检查四机两种 Combine 通路。"""
import repair

if __name__=='__main__':
    try:
        raise SystemExit(repair.main(recovery='cleanup'))
    except Exception as error:
        print('GREEN_CLEANUP_RECOVERY_ERROR',type(error).__name__,str(error)[:180])
        raise SystemExit(1)
