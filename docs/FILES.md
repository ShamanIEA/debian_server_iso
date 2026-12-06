# Карта файлов и восстановление проекта
Фактическое дерево TrueNAS предоставлено владельцем 06.12.2026 в 16:51. 5 каталогов, 21 файл на глубине 2, общий объём 1.9G. Внутреннее дерево build kit в данном выводе не раскрыто.

```text
Debian13-Base/
  build/
    debian-13.8-server-release.sh
    Debian_13.8_Server-SOURCES-20261206.tar.gz
    Debian_13.8_Server-SOURCES-20261206.tar.gz.sha256
    debian13-base-rc9-kit/
  images/
    Debian_13.8_Server.iso
    Debian_13.8_Server.iso.boot.txt
    Debian_13.8_Server.iso.changes.tsv
    Debian_13.8_Server.iso.packages.tsv
    Debian_13.8_Server.iso.pvd.txt
    Debian_13.8_Server.iso.sha256
    Debian_13.8_Server.iso.snapshot.txt
    Debian13-Base-v1.0.0-rc.8-amd64-unattended-offline.iso
    Debian13-Base-v1.0.0-rc.8-amd64-unattended-offline.iso.boot.txt
    Debian13-Base-v1.0.0-rc.8-amd64-unattended-offline.iso.sha256
    Debian13-Base-v1.0.0-rc.9-amd64-unattended-offline.iso
    Debian13-Base-v1.0.0-rc.9-amd64-unattended-offline.iso.boot.txt
    Debian13-Base-v1.0.0-rc.9-amd64-unattended-offline.iso.sha256
    Debian13-Base-v1.0.0-rc.9-amd64-unattended-offline.iso.snapshot.txt
  logs/
    audit-rc8.log
    build-iso-rc8.log
    build-iso-rc9.log
    build-release.log
```

| Файл / тип | Назначение |
|---|---|
| SOURCES tar.gz и .sha256 | Главный архив исправленных исходников, проверить checksum перед извлечением; хранить вместе |
| debian13-base-rc9-kit/ | Реализация RC.9: сборщик, APT resolver, installer/payload, системная настройка, deb-mag и тесты |
| release.sh | Финальная переупаковка только из принятого RC.9 |
| RC.8 ISO и SHA | Вход исторической сборки RC.9; сохранить, даже если RC.9 уже есть |
| RC.9 ISO и SHA | Вход исторической финальной упаковки; сохранить |
| FINAL ISO и SHA | Установочный образ пользователя; сохранить |
| .boot.txt | Отчёт El Torito/BIOS/UEFI/MBR/GPT; сравнивать при переупаковке |
| .pvd.txt | Primary Volume Descriptor и идентификаторы |
| .packages.tsv | Версии пакетов снимка; сравнивать новые версии |
| .changes.tsv | Изменения состава/версий пакетов |
| .snapshot.txt | Дата/идентификатор снимка; не путать с датой сборки |
| audit-rc8.log | История диагностики RC.8 |
| build-iso-rc8.log | Лог базовой сборки |
| build-iso-rc9.log | Ключевые этапы, APT, GPG, тесты и ошибки RC.9 |
| build-release.log | Финальная упаковка, размер, SHA и проверка метаданных |
| manifests/20261206/ (Git) | 105 запрошенных пакетов и target ABI из установленной ОС; не полный lockfile |

## Что сохранить для восстановления через год

На TrueNAS: всё дерево выше, с независимой резервной копией (не только снапшот на том же диске). В Git: распакованные проверенные исходники, скрипты, список запрошенных пакетов, точные манифесты, хеши и очищенные логи/отчёты. ISO и большие DEB хранить отдельно, не в обычной истории Git. Подписанный offline repo встроен в ISO; отдельного repo-cache в предоставленном текущем дереве нет. Не считать его обязательным существующим каталогом. При извлечении старого snapshot из ISO проверять подпись, индекс и хеши.

Порядок восстановления: получить архив и checksum, проверить sha256sum -c в build/, просмотреть tar -tzf, извлечь в отдельный каталог (не поверх действующей копии), проверить полный состав, сопоставить с Git, восстановить RC.8/RC.9/FINAL вместе с sidecar и логами. Не удалять архив до тестовой пересборки. При переносе файлов в Git исключить приватные ключи и секреты, в том числе в тестовых fixtures.

## Состояние импорта
06.12.2026 архив SOURCES скачан из GitHub, его SHA256 совпадает с .sha256, прочитаны 115 обычных файлов. 90 первоначально загруженных распакованных файлов совпали по размеру с соответствующими членами архива. Из архива дополнительно восстановлены шесть скрытых root-шаблонов и три регрессионных модуля (52 теста). В распакованном дереве теперь 99 файлов из архива. Остальные 16 файлов — историческая документация, отчёты и старые списки пакетов — хранятся внутри архива. Для полного исторического восстановления извлекать архив в отдельный каталог. ISO, пакетные TSV, sidecar и логи сборки хранятся на TrueNAS; повторная сборка и прогон тестов после импорта ещё не выполнены.

Скрытые файлы root загружены через GitHub API без изменения содержимого; веб-загрузка их пропускала. test-kit.sh проверяет root/.bashrc и root/.profile, а system/configure.sh устанавливает все шесть шаблонов. Не удалять их из распакованного kit. Сохранить регрессионные Python-тесты независимо от возраста.

## Дополнительная проверка исходников
Архив в build/ побайтово сравнен с оригинальным вложением владельца (136424 байта, SHA256 12c1e28edaac95d3648c8ee8c8c529831f27c795b155f18c6c6f196d6a6298e1). В [manifests/20261206/SOURCE-BLOBS.tsv](../manifests/20261206/SOURCE-BLOBS.tsv) сохранены размеры и Git SHA-1/SHA-256 всех 115 членов архива, а также самого архива и .sha256; suggested_git_mode — рекомендуемый mode для Git, не оригинальные POSIX права из архива. Это Git blob hashes (с заголовком blob), не обычные SHA256 файлов. Для полного исторического комплекта использовать неизменяемый архив. Скрытые root-шаблоны и все тесты обязательны.

Повторный локальный прогон test-kit.sh из извлечённого архива: 179 тестов, OK, exit 0; menu validation и shell/Python syntax OK, ShellCheck отсутствовал в локальной среде (устанавливается в Docker builder). Это проверка содержимого архива, не повторная сборка ISO.

Три контрольные суммы ISO также сохранены в [docs/iso-sha256.txt](iso-sha256.txt). Для проверки: cd "$BASE/images" && sha256sum -c "$REPO/docs/iso-sha256.txt". Корневые исторические packages.txt/packages-system.txt дают вместе 103 уникальных имени; авторитетный system/requested-packages.txt содержит 105, включая fail2ban и unattended-upgrades. Сохранять именно его.
