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
Доступны и внесены финальный release.sh, список 105 пакетов и target ABI. Бинарный SOURCES-архив виден в библиотеке, но недоступен для чтения/извлечения в текущей сессии. Полный RC.9 kit, пакетные TSV и sidecar ещё требуется импортировать с TrueNAS. Текущий Git не самодостаточен для полной пересборки; не выдавать его за полную резервную копию.
