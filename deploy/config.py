"""Configuration management and schema validation for deployment projects."""

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Union
import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

DEFAULT_EXCLUSIONS: List[str] = [
    ".git/",
    ".github/",
    "node_modules/",
    ".next/",
    "__pycache__/",
    ".pytest_cache/",
    ".venv/",
    "venv/",
    "coverage/",
    "test/",
    "tests/",
    "__tests__/",
    "*.log",
    ".env",
    ".env.local",
    ".env.development",
    ".DS_Store",
    "Thumbs.db",
    "*.pyc",
    ".idea/",
    ".vscode/",
]


class AuthenticationConfig(BaseModel):
    """SSH authentication settings."""
    method: Literal["ssh-key", "agent", "password"] = "ssh-key"
    private_key: Optional[str] = "~/.ssh/id_ed25519"
    passphrase_env: Optional[str] = "DEPLOY_SSH_PASSPHRASE"
    password_env: Optional[str] = "DEPLOY_SSH_PASSWORD"

    @model_validator(mode="before")
    @classmethod
    def check_plaintext_secrets(cls, values: Any) -> Any:
        if isinstance(values, dict):
            if "password" in values and values["password"]:
                raise ValueError(
                    "Plaintext passwords in configuration are prohibited. "
                    "Use 'password_env: DEPLOY_SSH_PASSWORD' and set the environment variable."
                )
            if "passphrase" in values and values["passphrase"]:
                raise ValueError(
                    "Plaintext passphrases in configuration are prohibited. "
                    "Use 'passphrase_env: DEPLOY_SSH_PASSPHRASE' and set the environment variable."
                )
        return values

    def get_password(self) -> Optional[str]:
        if self.method == "password" and self.password_env:
            return os.getenv(self.password_env)
        return None

    def get_passphrase(self) -> Optional[str]:
        if self.passphrase_env:
            return os.getenv(self.passphrase_env)
        return None

    def get_private_key_path(self) -> Optional[Path]:
        if self.method == "ssh-key" and self.private_key:
            expanded = os.path.expanduser(os.path.expandvars(self.private_key))
            return Path(expanded).resolve()
        return None


class ServerConfig(BaseModel):
    """Remote Linux VPS connection configuration."""
    host: str
    port: int = Field(default=22, ge=1, le=65535)
    username: str
    connect_timeout: int = Field(default=15, ge=1, le=300)
    strict_host_key_checking: bool = True
    known_hosts_file: Optional[str] = None
    use_tunnel: bool = True
    authentication: AuthenticationConfig = Field(default_factory=AuthenticationConfig)

    @field_validator("host", "username")
    @classmethod
    def not_empty(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Field cannot be empty")
        return stripped


class ProjectConfig(BaseModel):
    """Configuration for an individual project synchronization target."""
    name: str
    source: str
    destination: str
    production_env: Optional[str] = ".env-production"
    env_targets: List[str] = Field(default_factory=lambda: [".env"])
    backup_env: bool = True
    exclusions: List[str] = Field(default_factory=list)
    inclusions: List[str] = Field(default_factory=list)

    @field_validator("env_targets")
    @classmethod
    def validate_env_targets(cls, targets: List[str]) -> List[str]:
        if not targets:
            raise ValueError("'env_targets' must contain at least one relative path.")
        cleaned: List[str] = []
        for t in targets:
            norm = t.strip().replace("\\", "/")
            if not norm or norm.startswith("/") or ".." in Path(norm).parts:
                raise ValueError(f"Invalid env_target path '{t}': must be a safe relative path.")
            while norm.startswith("./"):
                norm = norm[2:]
            if not norm:
                raise ValueError(f"Invalid env_target path '{t}': must be a safe relative path.")
            if norm not in cleaned:
                cleaned.append(norm)
        return cleaned

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Project name cannot be empty")
        if not re.match(r"^[a-zA-Z0-9_\-]+$", cleaned):
            raise ValueError(f"Project name '{cleaned}' contains invalid characters. Use letters, numbers, hyphens, and underscores.")
        return cleaned

    @property
    def source_path(self) -> Path:
        """Normalized local source directory Path."""
        expanded = os.path.expanduser(os.path.expandvars(self.source))
        return Path(expanded).resolve()

    def get_all_exclusions(self, global_exclusions: Optional[List[str]] = None) -> List[str]:
        """Combine default baseline exclusions, global exclusions, and project exclusions."""
        combined = list(DEFAULT_EXCLUSIONS)
        if global_exclusions:
            for exc in global_exclusions:
                if exc not in combined:
                    combined.append(exc)
        for exc in self.exclusions:
            if exc not in combined:
                combined.append(exc)
        return combined


class DeploymentConfig(BaseModel):
    """Master deployment configuration."""
    server: ServerConfig
    global_exclusions: List[str] = Field(default_factory=list)
    projects: List[ProjectConfig]

    @field_validator("projects")
    @classmethod
    def validate_unique_projects(cls, projects: List[ProjectConfig]) -> List[ProjectConfig]:
        names = set()
        for p in projects:
            if p.name in names:
                raise ValueError(f"Duplicate project name detected: '{p.name}'")
            names.add(p.name)
        if not projects:
            raise ValueError("At least one project must be defined in 'projects'")
        return projects

    def get_project(self, name: str) -> Optional[ProjectConfig]:
        for p in self.projects:
            if p.name == name:
                return p
        return None


def _substitute_env_vars(data: Any) -> Any:
    """Recursively substitute ${VAR} or $VAR environment variables in strings."""
    pattern = re.compile(r"\$\{([^}]+)\}")

    if isinstance(data, dict):
        return {k: _substitute_env_vars(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [_substitute_env_vars(item) for item in data]
    elif isinstance(data, str):
        def repl(match: re.Match) -> str:
            var_name = match.group(1)
            default_val = ""
            if ":-" in var_name:
                var_name, default_val = var_name.split(":-", 1)
            return os.getenv(var_name, default_val)
        return pattern.sub(repl, data)
    return data


def load_config(config_path: Union[str, Path] = "deploy.yaml") -> DeploymentConfig:
    """Load, parse environment variables, and validate deployment configuration from YAML."""
    path = Path(config_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Configuration file not found at: {path}")

    with path.open("r", encoding="utf-8") as f:
        try:
            raw_data = yaml.safe_load(f)
        except yaml.YAMLError as exc:
            raise ValueError(f"YAML parsing error in {path}: {exc}") from exc

    if not isinstance(raw_data, dict):
        raise ValueError(f"Configuration root in {path} must be a dictionary/mapping.")

    interpolated = _substitute_env_vars(raw_data)
    return DeploymentConfig.model_validate(interpolated)

