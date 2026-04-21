if __name__ == '__main__':
    from .functions import *
    from . import main, __worker_loop
    main(locals())