# Console-first security — кандидат от 12.12.2026

Статус: **RC1 / NOT TESTED на реальном ISO**. Исторический FINAL 06.12.2026 и main остаются неизменными. Используется только принятый `Debian_13.8_Server.iso` с SHA256 631b5092edfcca3253e06c01ae0139c54f1dedb50d5b974386e55e355881fe7c. Новый результат: `Debian_13.8_Server-console-first-rc1.iso`. Это обновление конфигурации, не обновление Debian, ядра, D-I или APT snapshot.

## Согласовано с владельцем
- Первичная настройка через VNC/консоль; SSH service и socket выключены, root по SSH запрещён, ключи для непривилегированных пользователей включены, парольная аутентификация SSH выключена.
- IPv4/IPv6 firewall: INPUT/FORWARD DROP, OUTPUT ACCEPT, loopback, established/related, DHCP и ICMP сохраняются; новых входящих TCP-портов по умолчанию нет (включая 80/443/52526). HTTP(S) на выход и ответы разрешены.
- Root пароль: 5 случайных букв/цифр, дефис, 5 случайных спецсимволов !@#$%; всего 11 символов. Используется secrets. Не записывать пароль в журналы. Остальные правила отображения/ввода неизменны.
- deb-mag-help: прежний верхний уровень, Security → 19 ssh-setting. Добавлены 10 Enable and start SSH и 11 Stop and disable SSH. Root SSH policy read-only. Изменение порта при остановленном SSH не запускает службу и не открывает firewall. Восстановление конфигурации не должно запускать остановленный SSH.

## Первичная настройка
1. VNC: root и одноразово отображаемый пароль. Настроить hostname, сеть и DNS.
2. deb-mag-help → 21 users-setting: создать пользователя с sudo, установить его локальный пароль.
3. 19 ssh-setting → 5 Add public key: указать нового пользователя, не root, добавить публичный ключ. При необходимости изменить порт (1).
4. 20 firewall-setting → Open port: TCP выбранного порта, IPv4/IPv6 и при необходимости Source CIDR/interface. Не открывать 80/443 без необходимости.
5. 19 ssh-setting → 10 Enable and start SSH: ввести имя существующего sudo-пользователя. Проверки ключа, effective sshd config, firewall, listener; при ошибке listener служба выключается. Проверить новую SSH-сессию по ключу, не закрывая VNC.
6. 11 останавливает SSH и отключает автозапуск; правило firewall при необходимости закрывается отдельной командой. Docker-публикация портов не ограничивается только INPUT.

## Сборка
На .245, из отдельной копии ветки, через bash:
```bash
BASE=/mnt/data/torrents/iso/linux/Debian13-Base
set -o pipefail
bash build/console-first/build-iso.sh "$BASE" 2>&1 | tee "$BASE/logs/build-console-first-rc1.log"
```
Скрипт использует RAM/tmpfs 12 GiB, Docker network trash, 4 CPU, без privileged/socket, проверяет входной SHA, GPG, 683 DEB, boot metadata, неизменность всех неразрешённых к изменению файлов, shell syntax, меню, генератор пароля и регрессионные тесты нового кода. Выход не перезаписывается. Не изменять исходный FINAL. Тесты исходников можно отдельно запустить из корня ветки: `python3 build/console-first/test_patch.py -v`. В этой сессии сборка и Python тесты не запускались: нет доступа к локальному ISO и runtime не может скачать GitHub. Совпадение точек патча с распакованным исходным mag_core проверено статически; фактическое содержимое FINAL проверяет сам сборщик.

## Приёмка RC1
BIOS и UEFI без Secure Boot; offline установка; root console; 11 символов; отсутствие TCP listener SSH и новых входящих правил; исходящий HTTP(S)/DNS; смена порта до запуска не открывает порт; создание sudo и добавление ключа; открытие scoped firewall; включение, перезагрузка, вход по ключу; root SSH отказ; отключение SSH; restore при stopped SSH; отсутствие регрессий deb-mag. Все реальные сценарии пока NOT TESTED. Не объявлять новый релиз принятым до подтверждения владельца. Старые тесты и исходный архив сохраняются.
