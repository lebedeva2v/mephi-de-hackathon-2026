# mephi-de-hackathon-2026

## Настройка окружения

При разработке используется Python 3.14.4.

### Создание виртуального окружения

```powershell
python -m venv .venv
```

### Активация виртуального окружения

```powershell
.\.venv\Scripts\Activate.ps1
```

Если выполнение скриптов PowerShell запрещено, необходимо выполнить:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
```

Затем повторить активацию.

### Установка зависимостей

```powershell
python -m pip install -r requirements.txt
```

### Проверка зависимостей

```powershell
python -m pip check
```
