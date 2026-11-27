"""Command-line interface (CLI) for deployment orchestration."""

import sys
from pathlib import Path
from typing import Optional
import click

from deploy import __version__
from deploy.config import DeploymentConfig, ProjectConfig, load_config
from deploy.manifest import DeploymentManifest
from deploy.ssh_client import SSHClient
from deploy.sync_engine import SyncEngine, SyncError
from deploy.utils import format_bytes


def get_engine(config_path: str) -> SyncEngine:
    try:
        config = load_config(config_path)
        ssh_client = SSHClient(config.server)
        return SyncEngine(config, ssh_client)
    except Exception as exc:
        click.secho(f"Configuration / Initialization Error: {exc}", fg="red", err=True)
        sys.exit(1)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(version=__version__, prog_name="modular-deploy")
@click.option(
    "--config",
    "-c",
    default="deploy.yaml",
    help="Path to deployment YAML configuration file.",
    show_default=True,
    type=click.Path(),
)
@click.pass_context
def cli(ctx: click.Context, config: str):
    """Modular Remote Deployment & Incremental File Synchronization CLI."""
    ctx.ensure_object(dict)
    ctx.obj["CONFIG_PATH"] = config


@cli.command("check")
@click.pass_context
def check_cmd(ctx: click.Context):
    """Verify SSH connectivity, remote permissions, and environment setup."""
    engine = get_engine(ctx.obj["CONFIG_PATH"])
    server = engine.config.server

    click.echo(f"Validating SSH connectivity to {server.username}@{server.host}:{server.port}...")
    try:
        if getattr(server, "use_tunnel", False):
            engine.ssh.start_tunnel()
        success, msg = engine.ssh.test_connection()
        if not success:
            click.secho(f"FAILED: {msg}", fg="red", bold=True)
            sys.exit(1)

        click.secho(f"SUCCESS: {msg}", fg="green", bold=True)

        # Check destinations
        click.echo("\nVerifying remote project destinations:")
        for project in engine.config.projects:
            try:
                engine.ssh.ensure_remote_directory(project.destination)
                click.echo(f"  [{project.name}] Directory ready: {project.destination}")
            except Exception as exc:
                click.secho(f"  [{project.name}] Failed: {exc}", fg="red")
                sys.exit(1)

        click.secho("\nAll pre-flight checks passed successfully.", fg="green")
    except Exception as exc:
        click.secho(f"FAILED: {exc}", fg="red", bold=True)
        sys.exit(1)
    finally:
        engine.ssh.close_tunnel()


@cli.command("list")
@click.pass_context
def list_cmd(ctx: click.Context):
    """Display configured projects and destinations."""
    engine = get_engine(ctx.obj["CONFIG_PATH"])
    click.secho(f"Configured Projects (Server: {engine.config.server.host}):", bold=True)
    for p in engine.config.projects:
        src_exists = p.source_path.is_dir()
        env_file = p.source_path / (p.production_env or ".env-production")
        env_exists = env_file.is_file()

        click.echo(f"\n  Project: {click.style(p.name, bold=True, fg='cyan')}")
        click.echo(f"    Source:      {p.source_path} ({'found' if src_exists else click.style('MISSING', fg='red')})")
        click.echo(f"    Destination: {p.destination}")
        click.echo(f"    Prod Env:    {env_file.name} ({'found' if env_exists else click.style('not found', fg='yellow')})")
        if p.exclusions:
            click.echo(f"    Exclusions:  {', '.join(p.exclusions)}")


@cli.command("plan")
@click.argument("project_name", required=False)
@click.option("--all", "all_projects", is_flag=True, help="Preview all configured projects.")
@click.pass_context
def plan_cmd(ctx: click.Context, project_name: Optional[str], all_projects: bool):
    """Preview file changes and transfers without uploading (Dry-Run)."""
    engine = get_engine(ctx.obj["CONFIG_PATH"])

    targets = []
    if all_projects:
        targets = engine.config.projects
    elif project_name:
        p = engine.config.get_project(project_name)
        if not p:
            click.secho(f"Error: Project '{project_name}' not found in configuration.", fg="red", err=True)
            sys.exit(1)
        targets = [p]
    else:
        click.echo("Please specify a project name or pass --all.")
        sys.exit(1)

    for project in targets:
        click.secho(f"\n--- Deployment Plan for: {project.name} ---", bold=True, fg="blue")
        try:
            summary = engine.plan_project(project)
        except Exception as exc:
            click.secho(f"Plan error for '{project.name}': {exc}", fg="red")
            sys.exit(1)

        click.echo(f"Source:           {summary['source']}")
        click.echo(f"Destination:      {summary['destination']}")
        click.echo(f"Scanned Files:    {summary['total_scanned_files']}")
        click.echo(f"New Files:        {len(summary['new_files'])}")
        click.echo(f"Modified Files:   {len(summary['modified_files'])}")
        click.echo(f"Unchanged Files:  {len(summary['unchanged_files'])}")
        click.echo(f"Transfer Volume:  {format_bytes(summary['bytes_to_transfer'])}")
        click.echo(f"Prod Env Status:  {summary['env_status']}")

        if summary["new_files"]:
            click.echo("\n  [+] New files to transfer:")
            for rel, size in summary["new_files"][:15]:
                click.echo(f"      + {rel} ({format_bytes(size)})")
            if len(summary["new_files"]) > 15:
                click.echo(f"      ... and {len(summary['new_files']) - 15} more.")

        if summary["modified_files"]:
            click.echo("\n  [*] Modified files to transfer:")
            for rel, size in summary["modified_files"][:15]:
                click.echo(f"      * {rel} ({format_bytes(size)})")
            if len(summary["modified_files"]) > 15:
                click.echo(f"      ... and {len(summary['modified_files']) - 15} more.")


@cli.command("sync")
@click.argument("project_name", required=False)
@click.option("--all", "all_projects", is_flag=True, help="Synchronize all configured projects.")
@click.option("--delete", "delete_remote", is_flag=True, help="Delete remote files not present in local source.")
@click.option("-y", "--yes", is_flag=True, help="Confirm execution without interactive confirmation.")
@click.pass_context
def sync_cmd(ctx: click.Context, project_name: Optional[str], all_projects: bool, delete_remote: bool, yes: bool):
    """Transfer required files incrementally to the remote server."""
    engine = get_engine(ctx.obj["CONFIG_PATH"])

    targets = []
    if all_projects:
        targets = engine.config.projects
    elif project_name:
        p = engine.config.get_project(project_name)
        if not p:
            click.secho(f"Error: Project '{project_name}' not found in configuration.", fg="red", err=True)
            sys.exit(1)
        targets = [p]
    else:
        click.echo("Please specify a project name or pass --all.")
        sys.exit(1)

    if delete_remote and not yes:
        if not click.confirm(click.style("CAUTION: --delete will remove remote files not present locally. Proceed?", fg="yellow")):
            click.echo("Aborted.")
            sys.exit(0)

    try:
        if getattr(engine.config.server, "use_tunnel", False):
            engine.ssh.start_tunnel()
        for project in targets:
            click.secho(f"\n>>> Synchronizing Project: {project.name} <<<", bold=True, fg="cyan")

            def on_progress(msg: str):
                click.echo(f"  -> {msg}")

            try:
                result = engine.sync_project(project, progress_callback=on_progress, delete_remote=delete_remote)
                click.secho(
                    f"Completed in {result['duration_seconds']}s. "
                    f"Files processed: {result['synced_files_count']}.",
                    fg="green",
                    bold=True,
                )
                if result.get("env_result"):
                    click.echo(f"  -> {result['env_result']}")
            except Exception as exc:
                click.secho(f"Synchronization failed for {project.name}: {exc}", fg="red", bold=True)
                sys.exit(1)
    except Exception as exc:
        click.secho(f"Synchronization setup failed: {exc}", fg="red", bold=True)
        sys.exit(1)
    finally:
        engine.ssh.close_tunnel()


@cli.command("status")
@click.argument("project_name")
@click.pass_context
def status_cmd(ctx: click.Context, project_name: str):
    """Display latest deployment state and history for a project."""
    engine = get_engine(ctx.obj["CONFIG_PATH"])
    project = engine.config.get_project(project_name)
    if not project:
        click.secho(f"Error: Project '{project_name}' not found in configuration.", fg="red")
        sys.exit(1)

    manifest = DeploymentManifest(project.name, str(project.source_path), project.destination)
    data = manifest.data

    click.secho(f"\nDeployment Status for '{project_name}':", bold=True)
    status_color = "green" if data.get("last_status") == "SUCCESS" else "red" if data.get("last_status") == "FAILED" else "yellow"
    click.echo(f"  Last Status:       {click.style(str(data.get('last_status')), fg=status_color, bold=True)}")
    click.echo(f"  Last Deployment:   {data.get('last_deployment_time') or 'Never'}")
    click.echo(f"  Tracked Files:     {len(data.get('files', {}))}")

    pending = manifest.get_pending_or_failed()
    if pending:
        click.secho(f"  Pending / Failed:  {len(pending)} files need resumption", fg="yellow")
        for item in pending[:10]:
            click.echo(f"    ! {item}")
        if len(pending) > 10:
            click.echo(f"    ... and {len(pending) - 10} more.")


@cli.command("resume")
@click.argument("project_name")
@click.pass_context
def resume_cmd(ctx: click.Context, project_name: str):
    """Recover and continue an interrupted deployment session."""
    engine = get_engine(ctx.obj["CONFIG_PATH"])
    project = engine.config.get_project(project_name)
    if not project:
        click.secho(f"Error: Project '{project_name}' not found in configuration.", fg="red")
        sys.exit(1)

    manifest = DeploymentManifest(project.name, str(project.source_path), project.destination)
    if manifest.data.get("last_status") == "SUCCESS":
        click.secho(f"Project '{project_name}' last deployment was already SUCCESSFUL. Running incremental sync...", fg="green")

    ctx.invoke(sync_cmd, project_name=project_name, all_projects=False, delete_remote=False, yes=True)


@cli.command("verify")
@click.argument("project_name")
@click.pass_context
def verify_cmd(ctx: click.Context, project_name: str):
    """Audit remote file integrity against recorded local checksums."""
    engine = get_engine(ctx.obj["CONFIG_PATH"])
    project = engine.config.get_project(project_name)
    if not project:
        click.secho(f"Error: Project '{project_name}' not found in configuration.", fg="red")
        sys.exit(1)

    click.echo(f"Verifying remote checksums for project '{project_name}'...")
    try:
        if getattr(engine.config.server, "use_tunnel", False):
            engine.ssh.start_tunnel()
        report = engine.verify_project(project)
    except Exception as exc:
        click.secho(f"Verification check failed: {exc}", fg="red")
        sys.exit(1)
    finally:
        engine.ssh.close_tunnel()

    click.echo(f"Total Files Checked: {report['total_checked']}")
    click.echo(f"Verified Matching:   {report['verified_count']}")

    if report["missing_remote"]:
        click.secho(f"Missing on Remote:   {len(report['missing_remote'])}", fg="yellow")
        for item in report["missing_remote"]:
            click.echo(f"  - Missing: {item}")

    if report["mismatched"]:
        click.secho(f"Hash Mismatches:     {len(report['mismatched'])}", fg="red")
        for item in report["mismatched"]:
            click.echo(f"  ! Mismatched: {item['file']}")

    if report["status"] == "VERIFIED":
        click.secho("\nAll remote files successfully matched their local SHA-256 checksums.", fg="green", bold=True)
    else:
        click.secho("\nIntegrity audit detected discrepancies. Consider running 'deploy sync' to update.", fg="yellow", bold=True)
        sys.exit(1)


def main():
    cli()


if __name__ == "__main__":
    main()

