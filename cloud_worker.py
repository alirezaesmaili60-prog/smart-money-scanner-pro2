"""Explicit public-cloud collector entry; the Windows/local CLI is unchanged."""
import argparse
import asyncio
import logging
from pathlib import Path
import signal

from app import run_engine
from cloud_runtime import cloud_options,cloud_settings


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path)
    parser.add_argument('--cycles',type=int)
    args=parser.parse_args(argv)
    if args.cycles is not None and args.cycles<1:parser.error('cycles must be positive')
    options=cloud_options()
    if not options.enabled:return 0
    settings=cloud_settings(options,args.root)
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('httpcore').setLevel(logging.WARNING)
    async def launch():
        stop=asyncio.Event();loop=asyncio.get_running_loop()
        for event in (signal.SIGINT,signal.SIGTERM):
            try:loop.add_signal_handler(event,stop.set)
            except NotImplementedError:pass
        return await run_engine(settings,demo=options.demo,cycles=args.cycles,stop=stop,public_cloud=True)
    try:
        asyncio.run(launch())
        return 0
    except Exception as exc:
        # Do not print raw environment/configuration exception messages.
        logging.error('Cloud collector stopped (%s)',type(exc).__name__)
        return 2


if __name__=='__main__':raise SystemExit(main())
