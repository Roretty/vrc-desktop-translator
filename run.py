if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    from vrc_translator.app import main
    raise SystemExit(main())

