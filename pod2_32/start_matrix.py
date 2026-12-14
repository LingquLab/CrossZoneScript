"""核对退出流程后直接执行用户要求的完整矩阵。"""
import repair

if __name__=='__main__':
    try:raise SystemExit(repair.main(recovery='runtime'))
    except Exception as error:
        print('MATRIX_RUNTIME_PIPELINE_FAILED',type(error).__name__,str(error)[:220])
        raise SystemExit(1)
