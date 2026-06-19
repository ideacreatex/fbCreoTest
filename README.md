# FB CreoTest Admin

Локальная Python-админка для автоматизации Meta креотестов по трем форматам:

- FB mobile iOS -> App Store
- FB mobile iOS web redirect -> App Store
- FB web -> Website

## Запуск

```bash
python3 main.py
```

Откройте `http://127.0.0.1:8765`.

## Папки

- `data/videos/` - локальная библиотека видео.
- `data/exports/` - CSV для Meta.
- `data/creotest.db` - SQLite-хранилище запусков, видео и метрик.

## Meta Video Library

Для реальной загрузки креативов в Meta задайте переменные окружения:

```bash
export META_ACCESS_TOKEN="..."
export META_AD_ACCOUNT_ID="act_1234567890"
export META_API_VERSION="v23.0"
```

Если токены не заданы, кнопка загрузки в FB библиотеку работает в dry-run и фиксирует статус в админке.

## Метрики

В запуск можно импортировать CSV из Ads Manager/Appsflyer. Поддерживаются разные названия колонок:

- `Campaign Name`, `Ad Set Name`, `Ad Name`
- `Spend` / `Amount Spent`
- `Impressions`, `Clicks`, `Outbound Clicks`
- `Purchases`, `Trials`, `Conversions`, `Results`
- `CPA`, `Cost per Result`, `Cost per Purchase`, `Cost per Trial`
- `CTR`, `Hook Rate`, `3-second video views`
- `Post ID`, `Ad ID`, `Video ID`
- `Hours Since Start`

CSV победителей всегда формируется под перенос через `Use Existing Post`: новый креатив не создается, используется `Post ID` или `Ad ID` из импортированных метрик.

## Аналитика

Вкладка `Аналитика` строит отчет по импортированным метрикам запуска:

- общий spend, conversions, CPA, CTR, hook rate, ROAS;
- разбор по группам креативов;
- decision mix: победители, нет зацепа, точно выключить, наблюдать;
- детализация объявлений с reason по алгоритму.

Повторный импорт CSV не удваивает результат: аналитика берет последний срез по `Ad ID`, `Post ID`, `Video ID`, имени объявления или файлу.

### Выгрузка из Meta

В этой же вкладке можно сохранить Meta-настройки и подтянуть метрики напрямую из кабинетов:

- `Meta Access Token` - токен Marketing API с доступом к ads insights.
- `Ad Account IDs` - один или несколько кабинетов, например `act_123`.
- `Campaign IDs`, `Ad Set IDs`, `Ad IDs` - ID, которые появились после запуска рекламы через CSV.
- `Since` / `Until` - окно выгрузки.
- `Conversion Action Types` - action types, которые считать подпиской/триалом.

Кнопка `Выгрузить из FB` забирает Meta Insights на уровне объявлений, сохраняет их в метрики запуска и сразу обновляет аналитику.

Автовыгрузка запускается самим сервером админки каждые 30 минут в окне `08:00-21:00 Europe/Nicosia`. Вне этого окна запросы к Meta не выполняются. Если токен, кабинет или ID заполнены неверно, ошибка пишется в журнал синхронизации и показывается в понятном виде во вкладке `Аналитика`; при проблеме с токеном текущий автоматический слот не спамит остальные запуски.

Кнопка `Обновить аналитику` вручную запускает ту же Meta-выгрузку для выбранного запуска и затем обновляет отчет.
# fbCreoTest
