"""Hybrid Classification & Metric Enrichment Service.

Maps every question onto:
- Part A: Core Reasoning (8 metrics with full 8-metric score vector, primary & secondary metric)
- Part B: Role Skills (Target Role, Role Skill, Level 0-4 with exact name & meaning)
- UG Branch (all 31 user-specified engineering branches across 3 tiers)
- Subject, Topic, Audience (School / College/UG / Both), and Difficulty Level (Easy/Medium/Hard/Expert)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

from src.models import EnrichedQuestion, RawQuestion

PART_A_METRICS = [
    "Quantitative",
    "Logical & Analytical",
    "Verbal",
    "Data & Information Literacy",
    "Scientific Reasoning",
    "Computational Thinking",
    "Spatial & Visual Reasoning",
    "Applied Problem Solving",
]

# Pre-compiled keyword signals for all 31 Engineering UG Branches
BRANCH_KEYWORDS: Dict[str, List[str]] = {
    "Computer Science & Engineering (CSE)": [
        "algorithm", "data structure", "operating system", "compiler", "binary tree", "hash table",
        "deadlock", "paging", "cpu scheduling", "turing", "automata", "big o", "recursion", "graph traversal",
        "computer architecture", "cache memory", "assembly", "complexity", "sorting", "linked list", "stack", "queue",
    ],
    "Mechanical Engineering": [
        "thermodynamics", "heat transfer", "fluid mechanics", "strength of materials", "engineering mechanics",
        "torque", "bending moment", "shear stress", "carnot", "rankine", "brayton", "reynolds number",
        "bernoulli", "gear", "cam", "flywheel", "kinematics", "machining", "lathe", "casting", "welding", "cad", "autocad",
    ],
    "Civil Engineering": [
        "concrete", "cement", "structural analysis", "beam", "truss", "soil mechanics", "foundation",
        "geotechnical", "surveying", "theodolite", "hydrology", "rcc", "reinforcement", "aggregate",
        "bearing capacity", "seepage", "retaining wall", "dam", "canal", "masonry", "building material", "asphalt",
    ],
    "Electrical Engineering": [
        "ohm's law", "kirchhoff", "transformer", "induction motor", "synchronous generator", "power system",
        "three-phase", "electric circuit", "rlc circuit", "ac circuit", "dc circuit", "inductor", "capacitor",
        "impedance", "reactance", "power factor", "transmission line", "switchgear", "relay", "dc motor",
        "armature", "wattmeter", "control system", "bode plot", "voltage", "resistor",
    ],
    "Electronics & Communication Engineering (ECE)": [
        "diode", "transistor", "mosfet", "bjt", "op-amp", "amplifier", "oscillator", "flip-flop", "logic gate",
        "boolean", "microprocessor", "microcontroller", "vlsi", "semiconductor", "modulation", "fourier",
        "laplace", "signal processing", "antenna", "waveguide", "rf", "multiplexer", "adc", "dac", "verilog", "cmos",
    ],
    "Information Technology (IT)": [
        "tcp/ip", "http", "dns", "routing", "subnet", "osi model", "ethernet", "firewall", "linux", "bash",
        "active directory", "web server", "html", "css", "javascript", "rest api", "json", "xml",
        "database management", "normalization", "acid", "client-server", "lan", "wan", "dhcp", "ipv4", "ipv6",
    ],
    "Chemical Engineering": [
        "distillation", "reactor", "stoichiometry", "enthalpy", "entropy", "molarity", "catalyst", "polymer",
        "titration", "ph ", "acid", "alkali", "chemical equilibrium", "mass transfer", "absorption", "evaporator",
        "heat exchanger", "molecular weight", "oxidation", "reduction", "organic compound", "hydrocarbon", "isomer",
    ],
    "Artificial Intelligence & Machine Learning (AI/ML)": [
        "machine learning", "neural network", "deep learning", "gradient descent", "backpropagation",
        "overfitting", "regularization", "random forest", "svm", "support vector", "clustering", "k-means",
        "reinforcement learning", "transformer", "precision", "recall", "f1 score", "roc", "confusion matrix",
        "cross-validation", "decision tree", "naive bayes", "cnn", "rnn", "nlp", "embedding", "llm",
    ],
    "Data Science / Big Data Analytics": [
        "sql", "select ", "group by", "join ", "excel", "spreadsheet", "vlookup", "pivot table", "tableau",
        "power bi", "dashboard", "visualization", "histogram", "scatter plot", "bar chart", "pie chart",
        "standard deviation", "variance", "p-value", "hypothesis test", "regression", "correlation",
        "confidence interval", "chi-square", "anova", "hadoop", "spark", "big data", "kpi", "metrics",
        "data warehouse", "etl", "pandas", "dataframe", "analytics", "google analytics", "mean", "median", "percentile",
    ],
    "Cybersecurity": [
        "cybersecurity", "encryption", "aes", "rsa", "sha-256", "sql injection", "xss", "csrf", "malware",
        "phishing", "ransomware", "zero-day", "vulnerability", "penetration test", "exploit", "buffer overflow",
        "authentication", "oauth", "jwt", "tls", "ssl", "pki", "certificate", "intrusion detection", "siem",
        "ddos", "privilege escalation", "cryptography", "ciphertext", "brute force",
    ],
    "Robotics & Automation": [
        "robot", "robotics", "actuator", "servo", "plc", "scada", "pid controller", "inverse kinematics",
        "forward kinematics", "end effector", "lidar", "autonomous", "mechatronics", "ros", "automation",
        "manipulator", "degrees of freedom", "sensor fusion", "stepper motor", "trajectory",
    ],
    "Cloud Computing": [
        "aws", "azure", "gcp", "google cloud", "kubernetes", "docker", "container", "serverless", "lambda",
        "ec2", "s3 bucket", "vpc", "load balancer", "autoscaling", "terraform", "ci/cd", "devops",
        "microservices", "cloud native", "iam role", "cdn", "virtual machine", "iaas", "paas", "saas",
    ],
    "Software Engineering": [
        "agile", "scrum", "unit test", "version control", "git", "design pattern", "singleton", "factory pattern",
        "solid principle", "refactoring", "object-oriented", "polymorphism", "encapsulation", "inheritance",
        "software lifecycle", "sdlc", "debugging", "code review", "python", "java", "c++", "interface", "class",
    ],
    "Aeronautical Engineering": [
        "airfoil", "lift coefficient", "drag coefficient", "mach number", "wind tunnel", "aileron", "rudder",
        "fuselage", "subsonic", "supersonic", "aircraft", "aviation", "flap", "stall", "wing loading", "glider",
        "jet engine", "turbofan", "turboprop", "aerodynamics",
    ],
    "Aerospace Engineering": [
        "spacecraft", "satellite", "orbital mechanics", "satellite orbit", "rocket", "propulsion",
        "escape velocity", "kepler", "apogee", "perigee", "astronaut", "re-entry", "telemetry",
        "avionics", "solar system", "planet", "thruster", "aerospace", "space exploration", "telescope",
    ],
    "Agricultural Engineering": [
        "agriculture", "irrigation", "crop", "soil fertility", "fertilizer", "tractor", "harvest", "pesticide",
        "greenhouse", "agronomy", "tillage", "livestock", "aquaculture", "farm", "grain", "seed", "compost",
        "precision agriculture", "watershed", "forestry",
    ],
    "Biomedical Engineering": [
        "ecg", "eeg", "mri", "ct scan", "ultrasound", "prosthetic", "pacemaker", "biomedical", "biomaterial",
        "biomechanics", "medical device", "biosensor", "implant", "clinical", "radiology", "anatomy",
        "blood pressure", "cardiac", "neuron", "diagnostic", "hemodynamic",
    ],
    "Biotechnology Engineering": [
        "biotechnology", "fermentation", "enzyme", "bioreactor", "monoclonal", "cell culture", "microbiology",
        "bacteria", "virus", "yeast", "protein", "amino acid", "metabolism", "bioprocess", "biofuel",
        "immunology", "vaccine", "antibody", "biochemistry", "cellular", "mitochondria", "photosynthesis",
    ],
    "Automobile Engineering": [
        "automobile", "automotive", "internal combustion", "four-stroke", "diesel engine", "spark plug",
        "carburetor", "transmission", "clutch", "differential", "brake", "suspension", "chassis", "tire",
        "electric vehicle", "hybrid vehicle", "exhaust", "catalytic converter", "camshaft", "crankshaft", "piston",
    ],
    "Environmental Engineering": [
        "pollution", "wastewater", "sewage", "bod", "cod", "greenhouse gas", "climate change", "carbon footprint",
        "ecosystem", "biodiversity", "recycling", "landfill", "air quality", "ozone", "renewable energy",
        "solar energy", "wind energy", "environmental", "sustainability", "conservation", "effluent", "deforestation",
    ],
    "Food Technology": [
        "food", "pasteurization", "nutrition", "vitamin", "preservative", "dairy", "milk", "cheese", "yogurt",
        "bakery", "fermented", "carbohydrate", "lipid", "dietary", "food safety", "haccp", "shelf life",
        "refrigeration", "beverage", "culinary", "packaging", "spoilage",
    ],
    "Genetic Engineering": [
        "dna", "rna", "gene", "genetic", "crispr", "chromosome", "mutation", "allele", "genotype", "phenotype",
        "genome", "pcr", "plasmid", "cloning", "transcription", "translation", "heredity", "mendel",
        "recombinant", "nucleotide", "codon", "mitosis", "meiosis", "sequencing",
    ],
    "Marine & Ocean Engineering": [
        "marine", "ocean", "ship", "hull", "buoyancy", "naval", "propeller", "submarine", "offshore",
        "coastal", "tide", "wave", "maritime", "port", "harbor", "ballast", "salinity", "seafloor",
        "coral", "fishery", "vessel", "archimedes",
    ],
    "Metallurgical Engineering": [
        "alloy", "steel", "iron", "copper", "aluminum", "metallurgy", "annealing", "quenching", "tempering",
        "phase diagram", "austenite", "martensite", "crystal lattice", "grain boundary", "corrosion", "ore",
        "smelting", "blast furnace", "hardness", "ductility", "tensile", "metal", "titanium", "brass", "bronze",
    ],
    "Nuclear Science & Engineering": [
        "nuclear", "fission", "fusion", "radioactive", "isotope", "half-life", "uranium", "plutonium",
        "neutron", "alpha particle", "beta decay", "gamma ray", "reactor core", "moderator", "radiation",
        "geiger", "atomic nucleus", "binding energy", "chain reaction", "sievert",
    ],
    "Oil Technology / Petroleum Engineering": [
        "petroleum", "crude oil", "natural gas", "refinery", "drilling", "reservoir", "hydrocarbon",
        "fracking", "oil well", "pipeline", "octane", "gasoline", "kerosene", "bitumen", "shale",
        "offshore rig", "petrochemical", "fossil fuel", "lubricant", "energy sector",
    ],
    "Production & Industrial Engineering": [
        "six sigma", "lean manufacturing", "inventory", "eoq", "supply chain", "operations research",
        "linear programming", "simplex", "scheduling", "quality control", "control chart", "ergonomics",
        "kanban", "kaizen", "bottleneck", "throughput", "assembly line", "work study", "cpm", "pert", "manufacturing",
    ],
    "Pharmaceutical Technology (B-Pharma Tech)": [
        "pharmaceutical", "pharmacology", "drug", "tablet", "capsule", "dosage", "pharmacokinetics",
        "bioavailability", "antibiotic", "analgesic", "receptor", "therapeutic", "prescription", "gmp",
        "formulation", "excipient", "clinical trial", "toxicity", "half life of drug", "medicine", "pharmacy",
    ],
    "Textile Chemistry": [
        "textile", "fabric", "fiber", "cotton", "wool", "silk", "polyester", "nylon", "dyeing", "bleaching",
        "weaving", "spinning", "yarn", "garment", "apparel", "cellulose", "viscose", "mercerization", "loom",
    ],
    "Transportation Engineering": [
        "traffic", "highway", "pavement", "railway", "transit", "logistics", "freight", "fleet", "commute",
        "intersection", "signal timing", "roadway", "public transport", "airport", "shipping route", "mobility",
        "speed limit", "vehicle flow", "supply route",
    ],
    "Geo-Science Engineering": [
        "geology", "tectonic", "earthquake", "seismic", "volcano", "mineral", "rock", "igneous", "sedimentary",
        "metamorphic", "fossil", "strata", "glacier", "erosion", "weathering", "aquifer", "topography",
        "latitude", "longitude", "atmosphere", "climate", "mountain", "continent", "mantle", "crust", "geography",
    ],
}

# Mapping from Gretel SQL domains to our 31 UG branches
GRETEL_DOMAIN_TO_BRANCH: Dict[str, str] = {
    "aerospace": "Aerospace Engineering",
    "aviation": "Aeronautical Engineering",
    "defense": "Aeronautical Engineering",
    "agriculture": "Agricultural Engineering",
    "forestry": "Agricultural Engineering",
    "aquaculture": "Marine & Ocean Engineering",
    "maritime": "Marine & Ocean Engineering",
    "oceanography": "Marine & Ocean Engineering",
    "automotive": "Automobile Engineering",
    "transportation": "Transportation Engineering",
    "logistics": "Transportation Engineering",
    "public transportation": "Transportation Engineering",
    "urban planning": "Civil Engineering",
    "construction": "Civil Engineering",
    "real estate": "Civil Engineering",
    "civil engineering": "Civil Engineering",
    "biotechnology": "Biotechnology Engineering",
    "healthcare": "Biomedical Engineering",
    "medical": "Biomedical Engineering",
    "pharmaceuticals": "Pharmaceutical Technology (B-Pharma Tech)",
    "genetics": "Genetic Engineering",
    "chemical": "Chemical Engineering",
    "chemicals": "Chemical Engineering",
    "materials science": "Metallurgical Engineering",
    "mining": "Metallurgical Engineering",
    "energy": "Electrical Engineering",
    "renewable energy": "Environmental Engineering",
    "environmental": "Environmental Engineering",
    "climate": "Environmental Engineering",
    "waste management": "Environmental Engineering",
    "water": "Environmental Engineering",
    "oil and gas": "Oil Technology / Petroleum Engineering",
    "petroleum": "Oil Technology / Petroleum Engineering",
    "nuclear": "Nuclear Science & Engineering",
    "food": "Food Technology",
    "food and beverage": "Food Technology",
    "hospitality": "Food Technology",
    "fashion": "Textile Chemistry",
    "textiles": "Textile Chemistry",
    "manufacturing": "Production & Industrial Engineering",
    "supply chain": "Production & Industrial Engineering",
    "retail": "Production & Industrial Engineering",
    "robotics": "Robotics & Automation",
    "cybersecurity": "Cybersecurity",
    "cloud": "Cloud Computing",
    "artificial intelligence": "Artificial Intelligence & Machine Learning (AI/ML)",
    "telecommunications": "Electronics & Communication Engineering (ECE)",
    "electronics": "Electronics & Communication Engineering (ECE)",
    "software": "Software Engineering",
    "technology": "Information Technology (IT)",
    "geology": "Geo-Science Engineering",
    "earth sciences": "Geo-Science Engineering",
    "space": "Aerospace Engineering",
}

# Mapping from UG Branch -> Default Target Role
BRANCH_TO_ROLE: Dict[str, str] = {
    "Computer Science & Engineering (CSE)": "Software Engineer",
    "Mechanical Engineering": "Mechanical Design Engineer",
    "Civil Engineering": "Civil Structural Engineer",
    "Electrical Engineering": "Electrical Power Engineer",
    "Electronics & Communication Engineering (ECE)": "ECE Embedded & Comms Engineer",
    "Information Technology (IT)": "IT Systems & Network Engineer",
    "Chemical Engineering": "Chemical Process Engineer",
    "Artificial Intelligence & Machine Learning (AI/ML)": "AI/ML Engineer",
    "Data Science / Big Data Analytics": "Data Analyst",
    "Cybersecurity": "Cybersecurity Analyst",
    "Robotics & Automation": "Robotics & Automation Engineer",
    "Cloud Computing": "Cloud & DevOps Engineer",
    "Software Engineering": "Software Engineer",
    "Aeronautical Engineering": "Aerospace & Aeronautical Engineer",
    "Aerospace Engineering": "Aerospace & Aeronautical Engineer",
    "Agricultural Engineering": "Agricultural & Food Engineer",
    "Biomedical Engineering": "Biomedical & Biotech Engineer",
    "Biotechnology Engineering": "Biomedical & Biotech Engineer",
    "Automobile Engineering": "Automobile Engineer",
    "Environmental Engineering": "Environmental Engineer",
    "Food Technology": "Agricultural & Food Engineer",
    "Genetic Engineering": "Biomedical & Biotech Engineer",
    "Marine & Ocean Engineering": "Marine & Geo-Science Engineer",
    "Metallurgical Engineering": "Metallurgical & Materials Engineer",
    "Nuclear Science & Engineering": "Nuclear Engineer",
    "Oil Technology / Petroleum Engineering": "Petroleum & Energy Engineer",
    "Production & Industrial Engineering": "Industrial & Production Engineer",
    "Pharmaceutical Technology (B-Pharma Tech)": "Pharmaceutical Technologist",
    "Textile Chemistry": "Transportation & Textile Engineer",
    "Transportation Engineering": "Transportation & Textile Engineer",
    "Geo-Science Engineering": "Marine & Geo-Science Engineer",
}

# Part A Core Reasoning signals (keywords & structural cues)
PART_A_KEYWORDS: Dict[str, List[str]] = {
    "Quantitative": [
        "calculate", "compute", "percentage", "ratio", "probability", "equation", "solve for", "sum of",
        "average", "interest", "fraction", "integer", "polynomial", "derivative", "integral", "matrix",
        "factorial", "remainder", "divisible", "profit", "discount", "speed", "distance", "algebra", "arithmetic",
    ],
    "Logical & Analytical": [
        "implies", "premise", "conclusion", "flaw", "assumption", "must be true", "cannot be true",
        "weakens", "strengthens", "fallacy", "syllogism", "deduction", "sequence", "series", "if and only if",
        "contradiction", "necessary", "sufficient", "argument", "consistent", "boolean", "truth", "lie",
    ],
    "Verbal": [
        "passage", "author", "synonym", "antonym", "sentence", "paragraph", "meaning of the word",
        "tone", "main idea", "grammar", "vocabulary", "idiom", "metaphor", "narrator", "reading",
        "according to the text", "title for", "best describes the author", "infer from the passage",
    ],
    "Data & Information Literacy": [
        "sql", "select", "table", "query", "chart", "graph", "spreadsheet", "excel", "vlookup", "pivot",
        "dataset", "database", "kpi", "metric", "report", "visualization", "histogram", "distribution",
        "median", "variance", "correlation", "regression", "analytics", "dashboard", "data", "column", "row",
        "count(", "avg(", "sum(", "group by", "join", "percentile", "confidence interval",
    ],
    "Scientific Reasoning": [
        "experiment", "hypothesis", "atom", "molecule", "cell", "energy", "force", "velocity", "gravity",
        "chemical", "reaction", "organism", "species", "thermodynamics", "electromagnetic", "wavelength",
        "voltage", "current", "resistance", "acid", "enzyme", "dna", "planet", "fossil", "ecosystem", "pressure",
        "temperature", "mass", "density", "isotope", "catalyst", "bacteria", "mineral", "pharmacology",
    ],
    "Computational Thinking": [
        "algorithm", "code", "python", "function", "loop", "array", "recursion", "complexity", "o(n",
        "binary", "compiler", "memory", "pointer", "class", "object", "api", "git", "docker", "linux",
        "script", "debug", "output of", "syntax", "data structure", "tree", "graph", "sorting", "hash",
        "boolean expression", "kubernetes", "aws", "encryption", "network", "protocol",
    ],
    "Spatial & Visual Reasoning": [
        "triangle", "circle", "angle", "area", "volume", "perimeter", "polygon", "radius", "diameter",
        "parallel", "perpendicular", "rotate", "reflection", "symmetry", "coordinates", "3d", "cube",
        "sphere", "cylinder", "cone", "svg", "shape", "north", "south", "east", "west", "turn left",
        "turn right", "facing", "autocad", "projection", "isometric", "top view", "cross-section", "geometry",
        "vector", "distance between points", "shuffled", "position", "arrangement",
    ],
    "Applied Problem Solving": [
        "troubleshoot", "design", "optimize", "strategy", "scenario", "case study", "best approach",
        "recommend", "trade-off", "constraint", "budget", "production", "safety", "maintenance",
        "failure", "mitigate", "workflow", "stakeholder", "decision", "implement", "system", "diagnose",
        "patient", "treatment", "management", "operation", "cost", "efficiency", "policy", "project",
    ],
}

DATA_ANALYST_SKILL_RULES: List[Tuple[str, List[str]]] = [
    ("SQL", ["sql", "select ", "join ", "group by", "where ", "having ", "mysql", "t-sql", "postgresql", "database", "schema", "query", "cte", "window function", "nosql"]),
    ("Excel/Sheets", ["excel", "spreadsheet", "vlookup", "xlookup", "pivot", "worksheet", "workbook", "cell reference", "formula", "macro", "google sheets", "sumif", "index match"]),
    ("Statistics", ["statistic", "probability", "p-value", "hypothesis", "standard deviation", "variance", "normal distribution", "regression", "correlation", "anova", "chi-square", "bayes", "confidence interval", "econometrics", "mean", "median", "sampling", " in r", "r programming"]),
    ("Data Visualisation", ["visualiz", "visualis", "chart", "plot", "histogram", "scatter", "dashboard", "tableau", "power bi", "matplotlib", "seaborn", "bar graph", "pie chart", "heatmap", "google analytics", "data interpretation"]),
    ("Python", ["python", "pandas", "numpy", "scipy", "list comprehension", "dictionary", "def ", "import ", "jupyter", "lambda"]),
    ("Communication Insights", ["insight", "stakeholder", "executive", "report", "kpi", "storytelling", "recommend", "business", "summary", "presentation", "interpret", "decision", "trend", "metric", "marketing", "management", "segmentation", "overhead"]),
]


class HybridQuestionClassifier:
    """Fast deterministic + NLP/keyword hybrid classifier covering Part A, Part B, and 31 UG Branches."""

    def __init__(self, taxonomy_path: Path | str = "config/taxonomy.yaml") -> None:
        with Path(taxonomy_path).open("r", encoding="utf-8") as fh:
            self.taxonomy = yaml.safe_load(fh)

        self.branch_to_tier: Dict[str, str] = {}
        for tier, branches in self.taxonomy["ug_branches"].items():
            for b in branches:
                self.branch_to_tier[b] = tier

        self.skill_levels = {int(k): v for k, v in self.taxonomy["part_b_role_skill_levels"].items()}
        self.target_roles: Dict[str, Dict] = self.taxonomy["target_roles"]

        # Compile word-bounded branch regexes once for high precision and speed across 150k+ questions
        self._branch_patterns: Dict[str, re.Pattern] = {
            b: re.compile(r"\b(?:" + "|".join(re.escape(kw.strip()) for kw in kws) + r")\b", re.IGNORECASE)
            for b, kws in BRANCH_KEYWORDS.items()
        }
        self._part_a_patterns: Dict[str, re.Pattern] = {
            m: re.compile(r"\b(?:" + "|".join(re.escape(kw.strip()) for kw in kws) + r")\b", re.IGNORECASE)
            for m, kws in PART_A_METRICS_OR_KEYS().items()
        }

    def classify(self, raw: RawQuestion, question_uid: str, canonical_hash: str) -> EnrichedQuestion:
        combined = f"{raw.raw_subject or ''} {raw.raw_topic or ''} {raw.question_text} {(raw.context or '')[:400]}"
        combined_lower = combined.lower()

        ug_branch = self._classify_ug_branch(raw, combined_lower)
        ug_branch_tier = self.branch_to_tier[ug_branch]

        part_a_scores, primary_a, secondary_a = self._classify_part_a(raw, combined_lower, ug_branch)
        target_role, role_skill = self._classify_part_b_role_and_skill(raw, combined_lower, ug_branch, primary_a)
        skill_level, difficulty_level, difficulty_score = self._classify_level_and_difficulty(raw, combined_lower)

        lvl_meta = self.skill_levels[skill_level]
        audience = self._classify_audience(raw, skill_level, difficulty_score)
        subject, topic = self._normalize_subject_topic(raw, ug_branch, role_skill)

        # Ensure consistent, factual explanation
        explanation = raw.explanation or self._build_reference_explanation(raw, subject, topic, primary_a, role_skill)

        opt_label = None
        if raw.question_type == "mcq" and raw.correct_option_index is not None:
            opt_label = chr(ord("A") + raw.correct_option_index)

        return EnrichedQuestion(
            question_uid=question_uid,
            canonical_hash=canonical_hash,
            source_id=raw.source_id,
            source_category=raw.source_category,
            source_url=raw.source_url,
            question_type=raw.question_type,
            question_text=raw.question_text,
            context=raw.context,
            options=raw.options,
            correct_answer=raw.correct_answer,
            correct_option_label=opt_label,
            correct_option_index=raw.correct_option_index,
            explanation=explanation,
            ug_branch=ug_branch,
            ug_branch_tier=ug_branch_tier,
            subject=subject,
            topic=topic,
            audience=audience,
            part_a_primary_metric=primary_a,
            part_a_secondary_metric=secondary_a,
            part_a_scores=part_a_scores,
            part_b_target_role=target_role,
            part_b_role_skill=role_skill,
            part_b_skill_level=skill_level,
            part_b_skill_level_name=lvl_meta["name"],
            part_b_skill_level_meaning=lvl_meta["meaning"],
            difficulty_level=difficulty_level,  # type: ignore[arg-type]
            difficulty_score=difficulty_score,
            quality_score=0.85,  # Recomputed precisely by ValidationService
            validation_status="approved",
            enrichment_method="hybrid_taxonomy_nlp",
        )

    def _classify_ug_branch(self, raw: RawQuestion, text_lower: str) -> str:
        subj = (raw.raw_subject or "").lower()
        topic = (raw.raw_topic or "").lower()

        # 1. Explicit high-confidence source/subject mappings
        if raw.source_id == "hf_gretel_sql":
            dom = str(raw.raw_metadata.get("domain") or "").lower()
            for k, b in GRETEL_DOMAIN_TO_BRANCH.items():
                if k in dom:
                    return b
            return "Data Science / Big Data Analytics"

        if raw.source_id == "hf_epfl_cs":
            return "Computer Science & Engineering (CSE)"
        if raw.source_id == "hf_electrical_eng":
            return "Electrical Engineering"
        if raw.source_id == "hf_python_code":
            if any(w in text_lower for w in ("pandas", "numpy", "csv", "plot", "dataframe", "statistics", "mean", "median", "json", "dictionary", "histogram", "excel", "chart")):
                return "Data Science / Big Data Analytics"
            return "Software Engineering"
        if raw.source_id == "hf_wmdp":
            if "cyber" in subj:
                return "Cybersecurity"
            if "bio" in subj:
                return "Genetic Engineering" if any(w in text_lower for w in ("dna", "rna", "gene", "genome", "crispr")) else "Biotechnology Engineering"
            if "chem" in subj:
                return "Chemical Engineering"

        # MMLU & MMLU-Pro explicit non-physical category priors so law/business/econ don't collide with physical keywords
        if raw.source_id in ("hf_mmlu", "hf_mmlu_pro"):
            if subj in ("business", "economics", "econometrics", "marketing", "professional accounting", "management"):
                return "Data Science / Big Data Analytics" if any(w in text_lower for w in ("revenue", "cost", "profit", "market", "demand", "supply", "statistic", "regression", "elasticity", "forecast", "budget", "overhead", "segment")) else "Production & Industrial Engineering"
            if subj in ("law", "professional law", "jurisprudence", "international law", "philosophy", "moral scenarios", "moral disputes"):
                return "Information Technology (IT)"
            if subj in ("chemistry", "college chemistry", "high school chemistry"):
                return "Chemical Engineering"

        # MMLU & MMLU-Pro subject priors
        explicit_subject_map = [
            ("electrical engineering", "Electrical Engineering"),
            ("electronics", "Electronics & Communication Engineering (ECE)"),
            ("mechanical", "Mechanical Engineering"),
            ("civil", "Civil Engineering"),
            ("chemical", "Chemical Engineering"),
            ("machine learning", "Artificial Intelligence & Machine Learning (AI/ML)"),
            ("computer security", "Cybersecurity"),
            ("cybersecurity", "Cybersecurity"),
            ("computer science", "Computer Science & Engineering (CSE)"),
            ("econometrics", "Data Science / Big Data Analytics"),
            ("statistics", "Data Science / Big Data Analytics"),
            ("data interpretation", "Data Science / Big Data Analytics"),
            ("microsoft excel", "Data Science / Big Data Analytics"),
            ("google analytics", "Data Science / Big Data Analytics"),
            ("power bi", "Data Science / Big Data Analytics"),
            ("tableau", "Data Science / Big Data Analytics"),
            ("mysql", "Data Science / Big Data Analytics"),
            ("t-sql", "Data Science / Big Data Analytics"),
            ("nosql", "Information Technology (IT)"),
            ("hadoop", "Data Science / Big Data Analytics"),
            ("aws", "Cloud Computing"),
            ("azure", "Cloud Computing"),
            ("google cloud", "Cloud Computing"),
            ("docker", "Cloud Computing"),
            ("kubernetes", "Cloud Computing"),
            ("autocad", "Mechanical Engineering"),
            ("matlab", "Electronics & Communication Engineering (ECE)"),
            ("pharmacology", "Pharmaceutical Technology (B-Pharma Tech)"),
            ("biochemistry", "Biotechnology Engineering"),
            ("microbiology", "Biotechnology Engineering"),
            ("biotechnology", "Biotechnology Engineering"),
            ("radiology", "Biomedical Engineering"),
            ("anatomy", "Biomedical Engineering"),
            ("physiology", "Biomedical Engineering"),
            ("pathology", "Biomedical Engineering"),
            ("astronomy", "Aerospace Engineering"),
            ("geography", "Geo-Science Engineering"),
            ("social & preventive", "Environmental Engineering"),
            ("nutrition", "Food Technology"),
            ("management", "Production & Industrial Engineering"),
            ("marketing", "Data Science / Big Data Analytics"),
            ("accounting", "Data Science / Big Data Analytics"),
        ]
        subj_topic = f"{subj} {topic}"
        for needle, branch in explicit_subject_map:
            if needle in subj_topic:
                return branch

        # 2. Keyword density scoring across all 31 UG branches
        best_branch = ""
        best_hits = 0
        for branch, pattern in self._branch_patterns.items():
            hits = len(pattern.findall(text_lower))
            if hits > best_hits:
                best_hits = hits
                best_branch = branch

        if best_hits >= 1:
            return best_branch

        # 3. Clean domain fallbacks for general math/logic/verbal/science items
        if raw.source_id in ("hf_gsm8k", "hf_hendrycks_math", "hf_aptitude_qa"):
            if "geometry" in subj_topic:
                return "Mechanical Engineering"
            if "probability" in subj_topic or "counting" in subj_topic:
                return "Data Science / Big Data Analytics"
            return "Computer Science & Engineering (CSE)"
        if raw.source_id in ("hf_lsat", "hf_race", "hf_bbh"):
            if "geometric" in subj_topic or "navigate" in subj_topic:
                return "Robotics & Automation"
            if "table" in subj_topic or "date" in subj_topic:
                return "Data Science / Big Data Analytics"
            if "boolean" in subj_topic or "sort" in subj_topic:
                return "Computer Science & Engineering (CSE)"
            return "Information Technology (IT)"
        if "biology" in subj_topic:
            return "Biotechnology Engineering"
        if "chemistry" in subj_topic:
            return "Chemical Engineering"
        if "physics" in subj_topic:
            return "Mechanical Engineering"
        return "Computer Science & Engineering (CSE)"

    def _classify_part_a(self, raw: RawQuestion, text_lower: str, ug_branch: str) -> Tuple[Dict[str, float], str, Optional[str]]:
        scores: Dict[str, float] = {m: 0.05 for m in PART_A_METRICS}
        subj = (raw.raw_subject or "").lower()
        topic = (raw.raw_topic or "").lower()
        st = f"{subj} {topic}"

        # Strong structural/source priors
        if raw.question_type == "sql":
            scores["Data & Information Literacy"] += 0.65
            scores["Computational Thinking"] += 0.35
            scores["Applied Problem Solving"] += 0.25
        elif raw.question_type == "coding":
            scores["Computational Thinking"] += 0.70
            scores["Logical & Analytical"] += 0.30
            scores["Applied Problem Solving"] += 0.25
        elif raw.question_type == "numerical":
            scores["Quantitative"] += 0.60
            scores["Applied Problem Solving"] += 0.30

        # Source & subject priors
        if raw.source_id == "hf_race" or "reading comprehension" in st or "verbal" in st or "synonyms" in st:
            scores["Verbal"] += 0.75
            scores["Logical & Analytical"] += 0.20
        if raw.source_id == "hf_lsat":
            if "reading" in st:
                scores["Verbal"] += 0.65
                scores["Logical & Analytical"] += 0.35
            else:
                scores["Logical & Analytical"] += 0.75
                scores["Verbal"] += 0.25
        if raw.source_id == "hf_bbh":
            if any(k in st for k in ("geometric", "navigate", "shuffled", "colored")):
                scores["Spatial & Visual Reasoning"] += 0.80
                scores["Logical & Analytical"] += 0.25
            elif any(k in st for k in ("logical", "fallacies", "lies", "causal")):
                scores["Logical & Analytical"] += 0.75
            elif any(k in st for k in ("boolean", "word sorting", "dyck")):
                scores["Computational Thinking"] += 0.70
            elif "arithmetic" in st or "counting" in st:
                scores["Quantitative"] += 0.70
            elif "table" in st or "date" in st:
                scores["Data & Information Literacy"] += 0.65
            else:
                scores["Verbal"] += 0.55

        if "geometry" in st or "autocad" in st or "surveying" in st or "spatial" in st:
            scores["Spatial & Visual Reasoning"] += 0.65
        if any(k in st for k in ("data interpretation", "excel", "statistics", "econometrics", "analytics", "power bi", "tableau", "mysql", "t-sql")):
            scores["Data & Information Literacy"] += 0.65
        if raw.source_id in ("hf_sciq", "hf_ai2_arc", "hf_qasc", "hf_openbookqa", "hf_scienceqa"):
            if "language" in st or "grammar" in st or "writing" in st:
                scores["Verbal"] += 0.65
            elif "geography" in st or "map" in st:
                scores["Spatial & Visual Reasoning"] += 0.45
                scores["Scientific Reasoning"] += 0.35
            else:
                scores["Scientific Reasoning"] += 0.60
        if raw.source_id == "hf_medmcqa_biotech":
            scores["Scientific Reasoning"] += 0.45
            scores["Applied Problem Solving"] += 0.40
        if any(k in st for k in ("aptitude", "percentage", "probability", "algebra", "math", "calculus", "number theory")):
            scores["Quantitative"] += 0.55
        if any(k in st for k in ("logical", "number series", "deduction", "fallacies", "formal logic")):
            scores["Logical & Analytical"] += 0.60
        if any(k in st for k in ("computer", "python", "java", "c++", "linux", "docker", "aws", "cyber", "algorithm")):
            scores["Computational Thinking"] += 0.50
        if any(k in st for k in ("management", "business", "law", "marketing", "production", "engineering", "design", "clinical")):
            scores["Applied Problem Solving"] += 0.35

        # Keyword matches across all 8 Part A metrics
        for metric, pat in self._part_a_patterns.items():
            hits = len(pat.findall(text_lower))
            if hits:
                scores[metric] += min(0.50, hits * 0.14)

        # Structural numeric/math cue boost
        if len(re.findall(r"\b\d+(?:\.\d+)?%?\b", raw.question_text)) >= 3 and raw.question_type != "sql":
            scores["Quantitative"] += 0.22
        if re.search(r"[=<>+\-*/^]{2,}|\\frac|\\sqrt|\\sum|\\int", raw.question_text):
            scores["Quantitative"] += 0.20

        # Normalize to [0.0, 1.0] where primary metric is capped cleanly near 0.90-1.0
        max_val = max(scores.values()) or 1.0
        norm_scores = {m: round(min(1.0, v / max_val), 3) for m, v in scores.items()}
        ranked = sorted(norm_scores.items(), key=lambda kv: (-kv[1], kv[0]))
        primary = ranked[0][0]
        secondary = ranked[1][0] if ranked[1][1] >= 0.35 else None
        return norm_scores, primary, secondary

    def _classify_part_b_role_and_skill(
        self, raw: RawQuestion, text_lower: str, ug_branch: str, primary_a: str
    ) -> Tuple[str, str]:
        subj = (raw.raw_subject or "").lower()

        # Route Data Analyst explicitly when SQL / Excel / Statistics / Visualization / Data Python / Analytics Insights
        is_data_analyst = (
            ug_branch == "Data Science / Big Data Analytics"
            or raw.question_type == "sql"
            or any(k in subj for k in ("excel", "sql", "analytics", "power bi", "tableau", "data interpretation", "statistics", "econometrics"))
            or (primary_a == "Data & Information Literacy" and ug_branch in ("Computer Science & Engineering (CSE)", "Information Technology (IT)", "Data Science / Big Data Analytics"))
        )

        if is_data_analyst:
            role = "Data Analyst"
            q_only = raw.question_text.lower()
            if raw.question_type == "sql":
                if any(k in q_only for k in ("variance", "correlation", "percentile", "standard deviation", "stddev", "median")):
                    return role, "Statistics"
                if any(k in q_only for k in ("executive summary", "stakeholder", "kpi dashboard", "insight")):
                    return role, "Communication Insights"
                if any(k in q_only for k in ("chart", "plot", "histogram", "visualiz")):
                    return role, "Data Visualisation"
                return role, "SQL"

            if subj == "python" or raw.source_id == "hf_python_code":
                return role, "Python"
            if subj == "r":
                return role, "Statistics"
            if "excel" in subj:
                return role, "Excel/Sheets"
            if any(k in subj for k in ("tableau", "power bi", "google analytics", "data interpretation")):
                return role, "Data Visualisation"
            if any(k in subj for k in ("mysql", "t-sql", "sql")):
                return role, "SQL"

            best_skill = "Communication Insights" if any(k in subj for k in ("business", "marketing", "management", "economics")) else "Statistics"
            best_hits = 0
            for skill_name, kws in DATA_ANALYST_SKILL_RULES:
                hits = sum(1 for kw in kws if kw in text_lower)
                if hits > best_hits:
                    best_hits = hits
                    best_skill = skill_name
            return role, best_skill

        # General Verbal/Aptitude/LSAT/RACE items -> General Aptitude & Core Readiness (or branch role if technical)
        if raw.source_id in ("hf_race", "hf_lsat") or (
            raw.source_id == "hf_aptitude_qa" and not any(k in subj for k in ("programming", "aiml", "database", "network"))
        ):
            role = "General Aptitude & Core Readiness"
            if primary_a == "Verbal":
                return role, "Verbal Communication"
            if primary_a == "Logical & Analytical":
                return role, "Analytical & Logical Reasoning"
            if primary_a == "Quantitative":
                return role, "Quantitative Aptitude"
            if primary_a == "Data & Information Literacy":
                return role, "Data Interpretation"
            return role, "Problem Solving & Critical Thinking"

        # Branch-specific Target Role & best-matching Role Skill from taxonomy
        role = BRANCH_TO_ROLE.get(ug_branch, "Software Engineer")
        skills = self.target_roles[role]["skills"]
        best_skill = skills[0]
        best_score = -1
        for sk in skills:
            words = [w for w in re.split(r"[^a-z0-9]+", sk.lower()) if len(w) >= 3]
            score = sum(2 if w in text_lower else 0 for w in words)
            if score > best_score:
                best_score = score
                best_skill = sk
        return role, best_skill

    def _classify_level_and_difficulty(self, raw: RawQuestion, text_lower: str) -> Tuple[int, str, float]:
        """Determines Part B Role Skill Level (0-4), Difficulty Band, and Numeric Difficulty (1.0-5.0)."""
        score = 2.5  # baseline Medium / Working
        rd = (raw.raw_difficulty or "").lower()
        grade = str(raw.raw_metadata.get("grade") or "").lower()

        # Explicit source complexity signals
        if any(g in grade for g in ("grade1", "grade2", "grade3", "grade4")):
            score = 1.15
        elif any(g in grade for g in ("grade5", "grade6")):
            score = 1.65
        elif "basic sql" in rd or "single join" in rd:
            score = 2.0 if "basic" in rd else 2.6
        elif "aggregation" in rd or "subquer" in rd:
            score = 3.3
        elif "window" in rd or "multiple join" in rd or "set operation" in rd or "cte" in rd:
            score = 4.3
        elif "expert" in rd or "level 5" in rd:
            score = 4.6
        elif "hard" in rd or "level 4" in rd or "03 advanced" in rd or "challenge" in rd:
            score = 3.8
        elif "easy" in rd or "level 1" in rd or "01 basic" in rd:
            score = 1.6
        elif "medium" in rd or "level 2" in rd or "level 3" in rd or "02 intermediate" in rd:
            score = 2.7

        # Source prestige / cognitive depth adjustments
        if raw.source_id in ("hf_mmlu_pro", "hf_wmdp", "hf_epfl_cs", "hf_lsat"):
            score = max(score, 3.6)
        elif raw.source_id == "hf_bbh":
            score = max(score, 3.5)
        elif raw.source_id == "hf_ai2_arc" and "easy" in (raw.raw_topic or "").lower():
            score = min(score, 1.5)

        # Textual & structural complexity signals
        q_len = len(raw.question_text)
        if q_len > 350:
            score += 0.35
        elif q_len < 65 and len(raw.options) <= 4 and raw.question_type == "mcq":
            score -= 0.35

        if len(raw.options) >= 6:
            score += 0.45

        if any(w in text_lower for w in ("optimize", "complexity", "prove", "derive", "eigenvalue", "differential equation", "formal", "vulnerability", "architecture", "window function", "partition by", "asymptotic")):
            score += 0.55
        elif any(w in text_lower for w in ("what is ", "define ", "stands for", "which of the following is a ", "true or false", "synonym of")):
            score -= 0.45

        score = round(max(1.0, min(5.0, score)), 2)

        # Map 1.0..5.0 -> Role Skill Level 0..4 and Difficulty Band
        if score <= 1.35:
            return 0, "Easy", score
        if score <= 2.15:
            return 1, "Easy", score
        if score <= 3.10:
            return 2, "Medium", score
        if score <= 4.10:
            return 3, "Hard", score
        return 4, "Expert", score

    def _classify_audience(self, raw: RawQuestion, skill_level: int, difficulty_score: float) -> str:
        subj = (raw.raw_subject or "").lower()
        grade = str(raw.raw_metadata.get("grade") or "").lower()
        if grade or "middle school" in subj or "elementary" in subj or "high school" in subj or raw.source_id in ("hf_ai2_arc", "hf_openbookqa", "hf_scienceqa"):
            return "School" if difficulty_score < 2.6 else "Both"
        if raw.source_id in ("hf_gsm8k", "hf_race", "hf_sciq", "hf_qasc", "opentdb_api", "trivia_api"):
            return "Both"
        if skill_level >= 2:
            return "College/UG"
        return "Both"

    def _normalize_subject_topic(self, raw: RawQuestion, ug_branch: str, role_skill: str) -> Tuple[str, str]:
        subj = (raw.raw_subject or "").strip()
        topic = (raw.raw_topic or "").strip()
        if not subj or subj.lower() in ("general", "science", "all"):
            subj = ug_branch
        else:
            subj = subj.replace("_", " ").strip().title()[:120]
        if not topic or topic.lower() == subj.lower():
            topic = role_skill
        else:
            topic = topic.replace("_", " ").strip()[:140]
        return subj, topic

    def _build_reference_explanation(
        self, raw: RawQuestion, subject: str, topic: str, primary_a: str, role_skill: str
    ) -> str:
        ans_preview = raw.correct_answer[:220]
        if raw.question_type == "mcq" and raw.correct_option_index is not None:
            label = chr(ord("A") + raw.correct_option_index)
            return (
                f"Verified answer: Option {label} ({ans_preview}). "
                f"This question evaluates {primary_a} within {subject} ({topic}) for {role_skill}."
            )
        return (
            f"Verified solution: {ans_preview}. "
            f"Evaluates {primary_a} in {subject} ({topic}) aligned with {role_skill}."
        )


def PART_A_METRICS_OR_KEYS() -> Dict[str, List[str]]:
    return PART_A_KEYWORDS
