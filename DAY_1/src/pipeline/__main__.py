from pipeline import main

if __name__ == "__main__":
    # main() returns an exit code: 0 ok, non-zero failure.
    # SystemExit propagates it to the shell so cron/Airflow can alert on it.
    raise SystemExit(main())
