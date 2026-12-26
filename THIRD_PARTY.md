# Сторонние компоненты

[MIT](LICENSE) относится к собственному исходному коду SwarmDesk. Инсталлятор загружает движки, веб-библиотеки и пакеты Python отдельно. Архив исходников не содержит весов моделей, драйвера, каталогов с зависимостями или готовых исполняемых файлов движков.

| Компонент | Назначение | Условия из метаданных и репозиториев |
| --- | --- | --- |
| [OpenCode CLI 2.6.7](https://github.com/anomalyco/opencode) | Локальный сервер инструментов и сессий | MIT |
| [llama.cpp b13171](https://github.com/ggml-org/llama.cpp/tree/b13171) | Генерация, сервер, RPC | [MIT](https://github.com/ggml-org/llama.cpp/blob/b13171/LICENSE) |
| [InferSSD](https://github.com/wici-ai/inferssd) | Дополнительная сборка на основе llama.cpp | [Apache-2.0](https://github.com/wici-ai/inferssd/blob/main/LICENSE) и [уведомления](https://github.com/wici-ai/inferssd/blob/main/NOTICE) |
| FastAPI, Pydantic, pytest | HTTP API, типы, тесты | MIT |
| uvicorn, psutil, httpx, pywinauto | Сервер, система, сеть, UI Automation | BSD-3-Clause |
| pywin32, Pillow | Windows API и снимки экрана | PSF и MIT-CMU соответственно |
| cryptography, zeroconf | Сертификат LAN и обнаружение устройств | Apache-2.0 или BSD-3-Clause для cryptography, LGPL-2.1-or-later для [zeroconf](https://github.com/python-zeroconf/python-zeroconf) |
| React, React DOM, react-markdown, remark-gfm, Vite | Веб-приложение и сборка | MIT |
| Lucide React | Значки | ISC, см. также [уведомление Lucide](https://lucide.dev/license) |
| Onest, поставщик Fontsource | Шрифт, загружается локально | [SIL OFL 1.1](web/public/Onest-LICENSE.txt) |
| TypeScript, Playwright Core, pytest-asyncio | Сборка и тесты | Apache-2.0 |

Список прямых зависимостей сервера находится в [requirements.txt](requirements.txt). Состав npm, включая транзитивные зависимости, версии, поля license и integrity, записан в [web/package-lock.json](web/package-lock.json) и [engine/package-lock.json](engine/package-lock.json). Оригинальные лицензии пакетов остаются в каталогах установки. Для полного перечня установленного окружения используйте `python -m pip list` в виртуальном окружении или `uv pip list` из корня проекта. При распространении собранного клиента сохраняйте уведомления его зависимостей.

NVIDIA CUDA и драйверы распространяются на [условиях NVIDIA](https://docs.nvidia.com/cuda/eula/index.html). При установке с CUDA используется проприетарное ПО NVIDIA. Установка сборки CPU того же llama.cpp доступна через `python install.py --backend cpu`. Код приложения не требует подписки или платного API. Условия загрузки и использования выбранной модели смотрите у её автора. Расширения, устанавливаемые вручную, и сторонние системные программы имеют собственные лицензии.
