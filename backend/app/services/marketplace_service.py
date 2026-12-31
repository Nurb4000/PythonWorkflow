"""
Marketplace service — CRUD, search, validation for marketplace items and saved nodes.
"""
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.auth import User
from app.models.marketplace import MarketplaceItem, SavedNodeTemplate
from app.services.ai_service import AIService
from app.services.workflow_import_service import ImportResult, workflow_import_service

logger = logging.getLogger(__name__)

DEFAULT_CATEGORIES = [
    "Data / ETL",
    "Notifications",
    "Approvals & Tasks",
    "Reporting",
    "Integrations",
    "Schedules & Maintenance",
    "Onboarding",
    "General",
]

# In-memory cache, loaded from DB on first access
_categories_cache: Optional[List[str]] = None


async def get_categories(db: AsyncSession) -> List[str]:
    """Load marketplace categories from system_settings (falls back to defaults)."""
    global _categories_cache
    if _categories_cache is not None:
        return _categories_cache

    try:
        from app.api.system_settings import get_setting
        stored = await get_setting(db, "marketplace_categories", "")
        if stored:
            _categories_cache = json.loads(stored)
        else:
            _categories_cache = list(DEFAULT_CATEGORIES)
    except Exception:
        _categories_cache = list(DEFAULT_CATEGORIES)

    return _categories_cache


async def set_categories(db: AsyncSession, categories: List[str]) -> None:
    """Persist marketplace categories to system_settings and refresh cache."""
    global _categories_cache
    from app.api.system_settings import set_setting as _set_setting
    await _set_setting(db, "marketplace_categories", json.dumps(categories))
    _categories_cache = list(categories)


def reset_categories_cache() -> None:
    """Force reload categories from DB on next get_categories call."""
    global _categories_cache
    _categories_cache = None

SECRET_PATTERNS = [
    r"sk-[A-Za-z0-9]{20,}",
    r"Bearer\s+[A-Za-z0-9\-._~+/]+=*",
    r"api_key\s*=\s*['\"][^'\"]{8,}",
    r"password\s*=\s*['\"][^'\"]+",
    r"secret\s*=\s*['\"][^'\"]+",
]


class MarketplaceService:
    """Service for marketplace item CRUD, search, and validation."""

    def __init__(self):
        self.ai = AIService()

    # ── MarketplaceItem CRUD ──────────────────────────────────────────

    async def create_item(
        self,
        db: AsyncSession,
        item_type: str,
        name: str,
        description: str,
        category: str,
        tags: List[str],
        author_id: int,
        content: str,
        content_format: str,
        node_type: Optional[str] = None,
        status: str = "published",
        tenant_id: Optional[int] = None,
    ) -> MarketplaceItem:
        if item_type not in ("workflow", "node", "kb_article"):
            raise ValueError("item_type must be 'workflow', 'node', or 'kb_article'")

        if content_format not in ("xml", "json"):
            raise ValueError("content_format must be 'xml' or 'json'")

        if category and category not in await get_categories(db):
            raise ValueError(f"category must be one of {await get_categories(db)}")

        if item_type == "node":
            self._validate_node_content(content)
        else:
            self._validate_workflow_content(content, content_format)

        warnings = self._scan_secrets(content, item_type)
        if item_type == "workflow" and warnings:
            raise ValueError(
                f"Workflow contains potential secrets. Remove them before publishing: {'; '.join(warnings)}"
            )

        item = MarketplaceItem(
            tenant_id=tenant_id,
            item_type=item_type,
            name=name,
            description=description or "",
            category=category or "General",
            author_id=author_id,
            content=content,
            content_format=content_format,
            node_type=node_type,
            status=status or "published",
        )
        item.tags_list = tags or []

        db.add(item)
        await db.commit()
        await db.refresh(item)
        logger.info(f"Created marketplace item {item.id} ({name})")
        return item

    async def get_item(self, db: AsyncSession, item_id: int, tenant_id: Optional[int] = None) -> Optional[MarketplaceItem]:
        stmt = select(MarketplaceItem).where(MarketplaceItem.id == item_id)
        if tenant_id is not None:
            stmt = stmt.where(MarketplaceItem.tenant_id == tenant_id)
        stmt = stmt.options(selectinload(MarketplaceItem.author))
        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    async def list_items(
        self,
        db: AsyncSession,
        item_type: Optional[str] = None,
        search: Optional[str] = None,
        category: Optional[str] = None,
        tag: Optional[str] = None,
        status: Optional[str] = None,
        sort_by: str = "updated_at",
        sort_order: str = "desc",
        offset: int = 0,
        limit: int = 50,
        tenant_id: Optional[int] = None,
    ) -> Tuple[List[Dict[str, Any]], int]:
        base_query = select(
            MarketplaceItem.id,
            MarketplaceItem.item_type,
            MarketplaceItem.name,
            MarketplaceItem.description,
            MarketplaceItem.category,
            MarketplaceItem.tags,
            MarketplaceItem.author_id,
            MarketplaceItem.version,
            MarketplaceItem.content_format,
            MarketplaceItem.node_type,
            MarketplaceItem.status,
            MarketplaceItem.is_active,
            MarketplaceItem.downloads_count,
            MarketplaceItem.created_at,
            MarketplaceItem.updated_at,
            User.username.label("author_name"),
        ).outerjoin(User, User.id == MarketplaceItem.author_id)

        stmt = base_query
        if tenant_id is not None:
            stmt = stmt.where(MarketplaceItem.tenant_id == tenant_id)

        if item_type:
            stmt = stmt.where(MarketplaceItem.item_type == item_type)

        if status:
            stmt = stmt.where(MarketplaceItem.status == status)
        else:
            # FG2: Consistent soft-delete — require both published status and active flag
            stmt = stmt.where(
                MarketplaceItem.status == "published",
                MarketplaceItem.is_active.is_(True),
            )

        if search:
            pattern = f"%{search}%"
            stmt = stmt.where(
                or_(
                    MarketplaceItem.name.ilike(pattern),
                    MarketplaceItem.description.ilike(pattern),
                )
            )

        if category:
            stmt = stmt.where(MarketplaceItem.category == category)

        if tag:
            stmt = stmt.where(MarketplaceItem.tags.like(f"%\"{tag}\"%"))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_result = await db.execute(count_stmt)
        total = total_result.scalar() or 0

        valid_sort = {
            "name": MarketplaceItem.name,
            "updated_at": MarketplaceItem.updated_at,
            "created_at": MarketplaceItem.created_at,
            "downloads": MarketplaceItem.downloads_count,
        }
        sort_col = valid_sort.get(sort_by, MarketplaceItem.updated_at)
        stmt = stmt.order_by(sort_col.desc() if sort_order == "desc" else sort_col.asc())
        stmt = stmt.offset(offset).limit(limit)

        result = await db.execute(stmt)
        rows = result.mappings().all()

        items = []
        for r in rows:
            d = dict(r)
            try:
                d["tags"] = json.loads(d.get("tags", "[]"))
            except (json.JSONDecodeError, TypeError):
                d["tags"] = []
            items.append(d)

        return items, total

    async def update_item(
        self,
        db: AsyncSession,
        item_id: int,
        author_id: int,
        is_admin: bool,
        tenant_id: Optional[int] = None,
        **kwargs,
    ) -> Optional[MarketplaceItem]:
        item = await self.get_item(db, item_id, tenant_id=tenant_id)
        if not item:
            return None

        if not is_admin and item.author_id != author_id:
            raise ValueError("Only the author or an admin can update this item")

        allowed = {
            "name", "description", "category", "tags", "content",
            "content_format", "node_type", "status", "version",
        }
        for key, value in kwargs.items():
            if key in allowed and value is not None:
                setattr(item, key, value)

        if "tags" in kwargs and kwargs["tags"] is not None:
            item.tags_list = kwargs["tags"]

        if "content" in kwargs and item.item_type == "node":
            self._validate_node_content(kwargs["content"])

        await db.commit()
        await db.refresh(item)
        return item

    async def delete_item(
        self,
        db: AsyncSession,
        item_id: int,
        author_id: int,
        is_admin: bool,
        archive_only: bool = False,
        tenant_id: Optional[int] = None,
    ) -> Optional[MarketplaceItem]:
        item = await self.get_item(db, item_id, tenant_id=tenant_id)
        if not item:
            return None

        if not is_admin and item.author_id != author_id:
            raise ValueError("Only the author or an admin can delete this item")

        # Deletion is always a soft archive so installed copies keep their
        # provenance and download history stays meaningful.
        item.status = "archived"
        item.is_active = False

        await db.commit()
        return item

    # ── SavedNodeTemplate CRUD ────────────────────────────────────────

    async def create_saved_node(
        self,
        db: AsyncSession,
        user_id: int,
        step_type: str,
        title: str,
        description: str,
        definition: Dict[str, Any],
        condition_expr: str = "",
        is_enabled: bool = True,
        max_retries: int = 0,
        retry_delay_seconds: int = 0,
        failure_hook_url: str = "",
        source_marketplace_item_id: Optional[int] = None,
        tenant_id: Optional[int] = None,
    ) -> SavedNodeTemplate:
        if step_type not in self.ai.VALID_STEP_TYPES:
            raise ValueError(f"Invalid step_type: {step_type}")

        node = SavedNodeTemplate(
            tenant_id=tenant_id,
            user_id=user_id,
            step_type=step_type,
            title=title,
            description=description or "",
            condition_expr=condition_expr or "",
            is_enabled=is_enabled,
            max_retries=max_retries,
            retry_delay_seconds=retry_delay_seconds,
            failure_hook_url=failure_hook_url or "",
            source_marketplace_item_id=source_marketplace_item_id,
        )
        node.definition_dict = definition

        db.add(node)
        await db.commit()
        await db.refresh(node)
        return node

    async def list_saved_nodes(
        self,
        db: AsyncSession,
        user_id: int,
        tenant_id: Optional[int] = None,
    ) -> List[SavedNodeTemplate]:
        stmt = select(SavedNodeTemplate).where(
            SavedNodeTemplate.user_id == user_id,
            SavedNodeTemplate.is_enabled.is_(True),
        )
        if tenant_id is not None:
            stmt = stmt.where(SavedNodeTemplate.tenant_id == tenant_id)
        stmt = stmt.order_by(SavedNodeTemplate.created_at.desc())
        result = await db.execute(stmt)
        return result.scalars().all()

    async def get_saved_node(
        self,
        db: AsyncSession,
        node_id: int,
        user_id: int,
        tenant_id: Optional[int] = None,
    ) -> Optional[SavedNodeTemplate]:
        stmt = select(SavedNodeTemplate).where(
            SavedNodeTemplate.id == node_id,
            SavedNodeTemplate.user_id == user_id,
        )
        if tenant_id is not None:
            stmt = stmt.where(SavedNodeTemplate.tenant_id == tenant_id)
        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    async def delete_saved_node(
        self,
        db: AsyncSession,
        node_id: int,
        user_id: int,
        tenant_id: Optional[int] = None,
    ) -> bool:
        node = await self.get_saved_node(db, node_id, user_id, tenant_id=tenant_id)
        if not node:
            raise ValueError("Node template not found or access denied")
        node.is_enabled = False
        await db.commit()
        return True

    # ── Validation helpers ────────────────────────────────────────────

    def _validate_node_content(self, content: str) -> Dict[str, Any]:
        try:
            data = json.loads(content)
        except (json.JSONDecodeError, TypeError):
            raise ValueError("Node content must be valid JSON")

        if "step_type" not in data:
            raise ValueError("Node content must include 'step_type'")

        step_type = data["step_type"]
        if step_type not in self.ai.VALID_STEP_TYPES:
            raise ValueError(f"Invalid step_type: {step_type}")

        required = self.ai.VALID_STEP_TYPES.get(step_type, [])
        definition = data.get("definition", {})
        for field in required:
            if field not in definition:
                raise ValueError(f"Missing required field '{field}' in definition for step_type '{step_type}'")

        return data

    def _validate_workflow_content(self, content: str, content_format: str) -> None:
        if content_format == "json":
            try:
                json.loads(content)
            except (json.JSONDecodeError, TypeError):
                raise ValueError("Workflow content must be valid JSON")
        elif content_format == "xml":
            if "<WorkflowPackage" not in content and "<workflow" not in content.lower():
                raise ValueError("XML content must contain a WorkflowPackage root element")

    def _scan_secrets(self, content: str, item_type: str) -> List[str]:
        warnings = []
        for pattern in SECRET_PATTERNS:
            if re.search(pattern, content, re.IGNORECASE):
                warnings.append(f"Pattern matched: {pattern}")
        return warnings

    # ── Categories / tags ─────────────────────────────────────────────

    async def get_categories_and_tags(self, db: AsyncSession, tenant_id: Optional[int] = None) -> Dict[str, Any]:
        cat_stmt = select(MarketplaceItem.category, func.count(MarketplaceItem.id).label("count")).where(
            MarketplaceItem.status == "published",
            MarketplaceItem.is_active.is_(True),
        )
        if tenant_id is not None:
            cat_stmt = cat_stmt.where(MarketplaceItem.tenant_id == tenant_id)
        cat_stmt = cat_stmt.group_by(MarketplaceItem.category)
        cat_result = await db.execute(cat_stmt)
        categories = [{"name": r[0], "count": r[1]} for r in cat_result.all()]

        tag_counts: Dict[str, int] = {}
        all_stmt = select(MarketplaceItem.tags).where(
            MarketplaceItem.status == "published",
            MarketplaceItem.is_active.is_(True),
        )
        if tenant_id is not None:
            all_stmt = all_stmt.where(MarketplaceItem.tenant_id == tenant_id)
        all_result = await db.execute(all_stmt)
        for row in all_result.scalars().all():
            try:
                tags = json.loads(row) if row else []
                for t in tags:
                    tag_counts[t] = tag_counts.get(t, 0) + 1
            except (json.JSONDecodeError, TypeError):
                pass

        tag_cloud = [{"name": k, "count": v} for k, v in sorted(tag_counts.items(), key=lambda x: -x[1])]

        return {
            "categories": categories,
            "tagCloud": tag_cloud,
            "allCategories": await get_categories(db),
        }

    # ── Install ───────────────────────────────────────────────────────

    async def install_workflow_item(
        self,
        db: AsyncSession,
        item_id: int,
        user_id: int,
        options: Dict[str, Any],
    ) -> ImportResult:
        """Install a workflow marketplace item via the import service."""
        item = await self.get_item(db, item_id)
        if not item:
            raise ValueError(f"Marketplace item {item_id} not found")

        if item.item_type != "workflow":
            raise ValueError(f"Item {item_id} is not a workflow (type={item.item_type})")

        if item.status != "published":
            raise ValueError(f"Item {item_id} is not published (status={item.status})")

        filename = f"{item.name.lower().replace(' ', '-')}.{item.content_format}"
        result = await workflow_import_service.import_workflow(
            db,
            content=item.content,
            filename=filename,
            user_id=user_id,
            options=options,
        )

        if not result.errors:
            item.downloads_count = (item.downloads_count or 0) + 1
            await db.commit()
            logger.info(f"Installed workflow item {item.id} ({item.name}) for user {user_id}")

        return result

    async def install_node_item(
        self,
        db: AsyncSession,
        item_id: int,
        user_id: int,
    ) -> Dict[str, Any]:
        """Install a node marketplace item — returns step payload and saves to My Nodes."""
        item = await self.get_item(db, item_id)
        if not item:
            raise ValueError(f"Marketplace item {item_id} not found")

        if item.item_type != "node":
            raise ValueError(f"Item {item_id} is not a node (type={item.item_type})")

        if item.status != "published":
            raise ValueError(f"Item {item_id} is not published (status={item.status})")

        node_data = self._validate_node_content(item.content)

        saved_node = await self.create_saved_node(
            db,
            user_id=user_id,
            step_type=node_data["step_type"],
            title=node_data.get("title", item.name),
            description=node_data.get("description", item.description or ""),
            definition=node_data.get("definition", {}),
            condition_expr=node_data.get("condition_expr", ""),
            is_enabled=node_data.get("is_enabled", True),
            max_retries=node_data.get("max_retries", 0),
            retry_delay_seconds=node_data.get("retry_delay_seconds", 0),
            failure_hook_url=node_data.get("failure_hook_url", ""),
            source_marketplace_item_id=item.id,
        )

        item.downloads_count = (item.downloads_count or 0) + 1
        await db.commit()

        logger.info(f"Installed node item {item.id} ({item.name}) for user {user_id}")

        return {
            "step_payload": node_data,
            "saved_node": {
                "id": saved_node.id,
                "step_type": saved_node.step_type,
                "title": saved_node.title,
                "description": saved_node.description,
                "definition": saved_node.definition_dict,
                "condition_expr": saved_node.condition_expr,
                "is_enabled": saved_node.is_enabled,
                "max_retries": saved_node.max_retries,
                "retry_delay_seconds": saved_node.retry_delay_seconds,
                "failure_hook_url": saved_node.failure_hook_url,
            },
        }

    async def install_kb_article_item(
        self,
        db: AsyncSession,
        item_id: int,
        user_id: int,
        options: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Install a KB article marketplace item."""
        from app.models.services import KnowledgeBaseArticle

        item = await self.get_item(db, item_id)
        if not item:
            raise ValueError(f"Marketplace item {item_id} not found")

        if item.item_type != "kb_article":
            raise ValueError(f"Item {item_id} is not a KB article (type={item.item_type})")

        if item.status != "published":
            raise ValueError(f"Item {item_id} is not published (status={item.status})")

        # Parse content as JSON
        try:
            article_data = json.loads(item.content)
        except json.JSONDecodeError:
            raise ValueError("Invalid KB article content format")

        title = article_data.get("title", item.name)
        slug = article_data.get("slug", "")
        content = article_data.get("content", "")
        is_published = article_data.get("is_published", True)
        sort_order = article_data.get("sort_order", 0)

        # Check for duplicate slug
        if slug:
            existing = await db.execute(
                select(KnowledgeBaseArticle).where(KnowledgeBaseArticle.slug == slug)
            )
            if existing.scalar_one_or_none():
                # Generate unique slug
                import re
                base_slug = re.sub(r'[^\w\s-]', '', title.lower()).strip().replace(' ', '-').replace('_', '-')
                slug = f"{base_slug}-{item.id}"

        article = KnowledgeBaseArticle(
            title=title,
            slug=slug or f"{title.lower().replace(' ', '-')}-{item.id}",
            content=content,
            is_published=is_published,
            sort_order=sort_order,
        )
        db.add(article)
        await db.flush()

        item.downloads_count = (item.downloads_count or 0) + 1
        await db.commit()

        logger.info(f"Installed KB article item {item.id} ({item.name}) for user {user_id}")

        return {
            "article_id": article.id,
            "title": article.title,
            "slug": article.slug,
            "message": f"KB article '{title}' installed successfully",
        }

    # ── Preview / Audit ───────────────────────────────────────────────

    async def preview_item(
        self,
        db: AsyncSession,
        item_id: int,
    ) -> Dict[str, Any]:
        """Extract audit summary for review-before-install."""
        item = await self.get_item(db, item_id)
        if not item:
            raise ValueError(f"Marketplace item {item_id} not found")

        if item.status != "published":
            raise ValueError(f"Item {item_id} is not published (status={item.status})")

        if item.item_type == "workflow":
            return self._audit_workflow_content(item.content, item.content_format)
        else:
            return self._audit_node_content(item.content)

    async def get_workflow_graph(
        self,
        db: AsyncSession,
        item_id: int,
    ) -> Dict[str, Any]:
        """Parse workflow content and return graph-ready data for visual preview."""
        item = await self.get_item(db, item_id)
        if not item:
            raise ValueError(f"Marketplace item {item_id} not found")

        if item.status != "published":
            raise ValueError(f"Item {item_id} is not published (status={item.status})")

        if item.item_type != "workflow":
            raise ValueError(f"Item {item_id} is not a workflow (type={item.item_type})")

        try:
            if item.content_format == "json":
                data = json.loads(item.content)
                wf = data.get("workflow", {})
                steps = data.get("steps", [])
                start_refs = wf.get("config", {}).get("start_step_ids", [])
            else:
                data = self._parse_xml_for_graph(item.content)
                wf = data.get("workflow", {})
                steps = data.get("steps", [])
                start_refs = wf.get("config", {}).get("start_step_ids", [])
        except Exception as e:
            return {"start_step_ids": [], "steps": [], "error": str(e)}

        # Build refId -> numeric ID mapping (1-based sequential)
        ref_to_id: Dict[str, int] = {}
        for i, step in enumerate(steps, start=1):
            ref = step.get("refId", step.get("id", f"step-{i}"))
            ref_to_id[ref] = i

        # Remap steps to numeric IDs
        graph_steps = []
        for i, step in enumerate(steps, start=1):
            definition = dict(step.get("definition", {}))
            # Remap next_step_ids
            if "next_step_ids" in definition and isinstance(definition["next_step_ids"], list):
                definition["next_step_ids"] = [
                    ref_to_id.get(ref, -1) for ref in definition["next_step_ids"]
                ]
            # Remap single step refs
            for field in ("next_step_id", "data_source_step_id", "default_target_step_id"):
                if field in definition and isinstance(definition[field], str):
                    definition[field] = ref_to_id.get(definition[field], definition[field])
            # Remap routes[].target_step_id
            if "routes" in definition and isinstance(definition["routes"], list):
                for route in definition["routes"]:
                    if "target_step_id" in route and isinstance(route["target_step_id"], str):
                        route["target_step_id"] = ref_to_id.get(route["target_step_id"], route["target_step_id"])

            graph_steps.append({
                "id": i,
                "step_type": step.get("type", step.get("step_type", "unknown")),
                "definition": definition,
                "position": step.get("position", i - 1),
                "title": step.get("title", ""),
                "description": step.get("description", ""),
            })

        # Remap start_step_ids
        remapped_starts = []
        for ref in start_refs:
            if ref in ref_to_id:
                remapped_starts.append(ref_to_id[ref])

        return {
            "start_step_ids": remapped_starts,
            "steps": graph_steps,
        }

    def _parse_xml_for_graph(self, content: str) -> Dict[str, Any]:
        """Parse XML workflow package into structured data for graph rendering."""
        from defusedxml import ElementTree as ET
        from defusedxml.common import DefusedXmlException

        try:
            root = ET.fromstring(content)
        except (ET.ParseError, DefusedXmlException) as exc:
            raise ValueError(f"Invalid XML workflow package: {exc}") from exc
        data: Dict[str, Any] = {
            "workflow": {},
            "steps": [],
        }

        wf_el = root.find("Workflow")
        if wf_el is not None:
            data["workflow"]["name"] = wf_el.get("name", "")

            # Config / start_step_ids
            config_el = wf_el.find("Config")
            if config_el is not None:
                start_ids_el = config_el.find("StartStepIds")
                if start_ids_el is not None and start_ids_el.text:
                    parsed_ids = [s.strip() for s in start_ids_el.text.split(",") if s.strip()]
                    data["workflow"]["config"] = {"start_step_ids": parsed_ids}

            # Steps
            steps_el = wf_el.find("Steps")
            if steps_el is not None:
                for step_el in steps_el.findall("Step"):
                    ref_id = step_el.get("id", "")
                    step_data = {
                        "refId": ref_id,
                        "type": step_el.get("type", ""),
                        "position": int(step_el.get("position", "0")),
                        "title": (step_el.findtext("Title") or ""),
                        "description": (step_el.findtext("Description") or ""),
                    }
                    def_el = step_el.find("Definition")
                    if def_el is not None and def_el.text:
                        try:
                            step_data["definition"] = json.loads(def_el.text)
                        except json.JSONDecodeError:
                            step_data["definition"] = {}
                    else:
                        step_data["definition"] = {}
                    data["steps"].append(step_data)

        return data

    def _audit_workflow_content(self, content: str, content_format: str) -> Dict[str, Any]:
        """Extract audit info from a workflow package."""
        audit: Dict[str, Any] = {
            "item_type": "workflow",
            "step_types": [],
            "external_urls": [],
            "has_custom_code": False,
            "has_database_query": False,
            "forms_referenced": [],
            "groups_referenced": [],
            "email_recipients": [],
            "warnings": [],
        }

        try:
            if content_format == "json":
                data = json.loads(content)
            else:
                data = self._parse_xml_for_audit(content)
        except Exception as e:
            audit["warnings"].append(f"Could not fully parse content: {e}")
            return audit

        steps = data.get("steps", [])
        for step in steps:
            step_type = step.get("type", step.get("step_type", "unknown"))
            audit["step_types"].append(step_type)

            definition = step.get("definition", {})
            self._extract_audit_fields(definition, audit, step_type)

        workflow_data = data.get("workflow", {})
        audit["workflow_name"] = workflow_data.get("name", "")
        audit["steps_count"] = len(steps)
        audit["forms_count"] = len(data.get("forms", []))
        audit["groups_count"] = len(data.get("groups", []))
        audit["schedules_count"] = len(data.get("schedules", []))

        audit["step_types"] = list(set(audit["step_types"]))
        audit["external_urls"] = list(set(audit["external_urls"]))
        audit["email_recipients"] = list(set(audit["email_recipients"]))

        return audit

    def _audit_node_content(self, content: str) -> Dict[str, Any]:
        """Extract audit info from a node template."""
        audit: Dict[str, Any] = {
            "item_type": "node",
            "step_types": [],
            "external_urls": [],
            "has_custom_code": False,
            "has_database_query": False,
            "forms_referenced": [],
            "groups_referenced": [],
            "email_recipients": [],
            "warnings": [],
        }

        try:
            node_data = json.loads(content)
        except (json.JSONDecodeError, TypeError) as e:
            audit["warnings"].append(f"Could not parse node content: {e}")
            return audit

        step_type = node_data.get("step_type", "unknown")
        audit["step_types"] = [step_type]
        definition = node_data.get("definition", {})
        self._extract_audit_fields(definition, audit, step_type)
        audit["node_title"] = node_data.get("title", "")

        # Also check top-level node fields for URLs (e.g. failure_hook_url)
        for field in ("failure_hook_url", "webhook_url", "url"):
            val = node_data.get(field)
            if val and isinstance(val, str) and val.startswith(("http://", "https://")):
                audit["external_urls"].append(val)

        audit["external_urls"] = list(set(audit["external_urls"]))
        audit["email_recipients"] = list(set(audit["email_recipients"]))

        return audit

    def _extract_audit_fields(
        self,
        definition: Dict[str, Any],
        audit: Dict[str, Any],
        step_type: str,
        depth: int = 0,
    ) -> None:
        """Recursively extract URLs, code, SQL, and email from a step definition."""
        if depth > 10:  # Prevent infinite recursion on circular references
            return
        if step_type == "custom_code":
            audit["has_custom_code"] = True
            code = definition.get("code", "")
            if code:
                audit["warnings"].append(
                    f"Custom code present ({len(code)} chars). Review before installing."
                )

        if step_type == "database_query":
            audit["has_database_query"] = True
            query = definition.get("query", definition.get("sql", ""))
            if query:
                audit["warnings"].append(
                    f"Database query present ({len(query)} chars). Review before installing."
                )

        url_fields = {"url", "webhook_url", "failure_hook_url", "endpoint"}
        for field in url_fields:
            val = definition.get(field)
            if val and isinstance(val, str) and val.startswith(("http://", "https://")):
                audit["external_urls"].append(val)

        if step_type == "email":
            to = definition.get("to", "")
            if to:
                if isinstance(to, list):
                    audit["email_recipients"].extend(to)
                elif isinstance(to, str):
                    for addr in re.split(r"[;,]\s*", to):
                        addr = addr.strip()
                        if addr:
                            audit["email_recipients"].append(addr)

        form_id = definition.get("form_id")
        if form_id:
            audit["forms_referenced"].append(str(form_id))

        group_id = definition.get("assigned_group_id")
        if group_id:
            audit["groups_referenced"].append(str(group_id))

        for key, val in definition.items():
            if isinstance(val, str) and (val.startswith("http://") or val.startswith("https://")):
                audit["external_urls"].append(val)
            elif isinstance(val, dict):
                self._extract_audit_fields(val, audit, step_type, depth + 1)
            elif isinstance(val, list):
                for item in val:
                    if isinstance(item, dict):
                        self._extract_audit_fields(item, audit, step_type, depth + 1)

    def _parse_xml_for_audit(self, content: str) -> Dict[str, Any]:
        """Minimal XML parser for audit extraction (mirrors import service logic)."""
        from defusedxml import ElementTree as ET
        from defusedxml.common import DefusedXmlException

        try:
            root = ET.fromstring(content)
        except (ET.ParseError, DefusedXmlException) as exc:
            raise ValueError(f"Invalid XML workflow package: {exc}") from exc
        data: Dict[str, Any] = {
            "workflow": {},
            "steps": [],
            "schedules": [],
            "forms": [],
            "groups": [],
        }

        wf_el = root.find("Workflow")
        if wf_el is not None:
            data["workflow"]["name"] = wf_el.get("name", "")

            steps_el = wf_el.find("Steps")
            if steps_el is not None:
                for step_el in steps_el.findall("Step"):
                    step_data = {
                        "type": step_el.get("type", ""),
                        "title": (step_el.findtext("Title") or ""),
                    }
                    def_el = step_el.find("Definition")
                    if def_el is not None and def_el.text:
                        try:
                            step_data["definition"] = json.loads(def_el.text)
                        except json.JSONDecodeError:
                            step_data["definition"] = {}
                    else:
                        step_data["definition"] = {}
                    data["steps"].append(step_data)

            sched_el = wf_el.find("Schedules")
            if sched_el is not None:
                data["schedules"] = list(sched_el.findall("Schedule"))

        forms_section = root.find("Forms")
        if forms_section is not None:
            data["forms"] = list(forms_section.findall("Form"))

        groups_section = root.find("Groups")
        if groups_section is not None:
            data["groups"] = list(groups_section.findall("Group"))

        return data


marketplace_service = MarketplaceService()
